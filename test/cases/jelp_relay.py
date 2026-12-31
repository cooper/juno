# JELP relaying (#381): commands a server has no handler for are passed on by
# the rules other servers send in FWD, messages with a for tag are routed to
# that server, and burst exchanges (BAN, ACCT) run across servers without the
# module.
from lib.harness import *
from lib.common import *
from lib.accounts import *

BAN_FWD = ['BAN:t', 'BANDEL:b', 'BANIDK:t', 'BANINFO:b']
ACCT_FWD = ['ACCT:ts', 'ACCTDEL:bs', 'ACCTIDK:ts', 'ACCTINFO:bs']

# a fake JELP server with its own name and SID. relay1.test and relay2.test
# have connect blocks which allow account data over plaintext.
class Relay(Fake):
    def __init__(s, port, name, sid):
        s.sock = raw(port)
        s.buf, s.log = b'', []
        s.sid = sid
        s.send(f'SERVER {sid} {name} 22.00 13.40 {int(time.time())} :relay',
               'PASS test')
        s.ready = s.wait(lambda l: l in ('READY', '<closed>'), 10) == 'READY'
        if s.ready:
            s.send('READY')

    def pong(s, ping):
        s.send(f':{s.sid} PONG ' + ' '.join(params_of(ping)))

def source_of(line):
    return strip_tags(line).split(' ')[0][1:]

def fwd_of(lines):
    return {source_of(l): params_of(l) for l in lines if cmd_of(l) == 'FWD'}

@test
def jelp_relays_what_it_does_not_handle():
    # a.test and b.test don't run Account. relay1.test and relay2.test are
    # linked to them, each with a server behind it which does.
    ob = oper('rb', B)
    r1 = Relay(A, 'relay1.test', '7')
    r2 = Relay(B, 'relay2.test', '8')
    f = Fake(B)     # fake.test: its link doesn't allow account data
    try:
        assert r1.ready and r2.ready and f.ready, 'fake servers not linked'
        far = ACCT_FWD + ['XTEST:b']
        now = int(time.time())
        for r, sid in ((r1, '7'), (r2, '8')):
            r.send(f':{sid} BURST {now}', f':{sid} FWD',
                   f':{sid} SID {sid}7 far{sid}.test 22.00 13.40 {now} :behind',
                   f':{sid}7 FWD ' + ' '.join(far),
                   f':{sid} ENDBURST {now}')
        r1.read(1.5)
        r2.read(0.5)
        f.read(0.5)

        # a.test's own rules, and those of the servers behind relay2.test
        fwd = fwd_of(r1.log)
        assert set(BAN_FWD) <= set(fwd.get('0', [])), f"a.test's FWD: {fwd}"
        assert fwd.get('8') == [] and fwd.get('87') == far, f'relayed: {fwd}'

        r1.send(':77 XTEST one two',                    # broadcast
                '@for=87 :77 ACCT alice,100,90',        # to one server
                ':77 ACCT bob,100,90',                  # without for: dropped
                '@added=90;modified=100 :77 ACCTINFO alice',
                ':77 NOPE x',                           # no rule
                '@for=87 :77 NOPE y',
                ':87 XTEST spoofed')                    # 87 isn't behind r1
        got = r2.read(2)
        for want in (':77 XTEST one two', '@for=87 :77 ACCT alice,100,90',
                     '@added=90;modified=100 :77 ACCTINFO alice'):
            assert want in got, f'{want!r} not relayed: {got}'
        bad = find(got, lambda l: 'NOPE' in l or 'bob' in l or 'spoofed' in l)
        assert not bad, f'relayed when it should not be: {bad}'

        # account data doesn't go over fake.test's plaintext link
        got = f.read(0.5)
        assert ':77 XTEST one two' in got, f'not relayed to fake.test: {got}'
        assert not find(got, lambda l: cmd_of(l).startswith('ACCT')), \
            f'account data relayed over plaintext: {got}'
        assert find(ob.read(1), lambda l:
                    'Not relaying ACCTINFO over fake.test (9)' in l), \
            'opers not told account data was held back'
    finally:
        for x in (r1, r2, f):
            x.close()

@test
def jelp_for_tag_requests_still_routed():
    # WHOIS already had a for tag naming the server it's for. it has no relay
    # rule, so its own handler still routes it, here through a.test.
    r = Relay(A, 'relay1.test', '7')
    try:
        assert r.ready, 'relay1.test not linked'
        now, n = int(time.time()), nick('fw')
        r.send(f':7 BURST {now}', ':7 FWD',
               f':7 SID 77 far7.test 22.00 13.40 {now} :behind',
               f':77 UID 77a {now} +i {n} u far.example far.example '
               f'192.0.2.1 :far user',
               f':7 ENDBURST {now}')
        r.read(1)
        b = client('fwb', B)
        b.send(f'WHOIS {n} {n}')
        assert r.wait(lambda l: cmd_of(l) == 'WHOIS' and
                      tags_of(l).get('for') == '77'), \
            f'remote WHOIS not routed: {r.log[-5:]}'
    finally:
        r.close()

@test
def jelp_bans_sync_across_a_server_without_ban():
    # fake.test links to c.test and says it handles nothing, with far.test
    # behind it, which handles bans. c.test and far.test run the burst
    # exchange with each other through fake.test.
    need_e()
    oc, oe = oper('fbc', C_PORT), oper('fbe', E_PORT)
    near_mask = f'*@{nick("near")}.example'
    oc.send(f'KLINE 1h {near_mask} :relay test')
    assert oc.wait('added by'), 'K-line not added'

    f = Fake(C_PORT)
    try:
        assert f.ready, f'not linked to c.test: {f.log}'
        f.read(1.5)
        near = find(f.log, lambda l: cmd_of(l) == 'BAN')
        assert near, f'no BAN in the burst: {f.log}'
        items = params_of(near[0])
        near_id = items[-1].split(',')[0]

        now = int(time.time())
        f.send(f':9 BURST {now}', ':9 FWD',
               f':9 SID 97 far.test 22.00 13.40 {now} :handles bans',
               ':97 FWD ' + ' '.join(BAN_FWD + ACCT_FWD),
               f':97 SID 98 farther.test 22.00 13.40 {now} :behind far.test',
               ':98 FWD ' + ' '.join(BAN_FWD),
               f':9 SID 96 old.test 22.00 13.40 {now} :never sends FWD',
               f':96 SID 95 behind.test 22.00 13.40 {now} :behind old.test',
               ':95 FWD ' + ' '.join(BAN_FWD),
               f':9 ENDBURST {now}')
        got = f.read(2)

        # only far.test: farther.test is behind it, and old.test doesn't
        # relay. e.test leaves it to c.test, which handles bans. no account
        # data, as fake.test's link is plaintext.
        far = find(got, lambda l: cmd_of(l) in ('BAN', 'ACCT', 'ACCTDEL'))
        assert far == ['@for=97 :2 BAN ' + ' '.join(items)], \
            f'burst exchanges started: {far}'

        # far.test asks for c.test's ban, and offers one c.test doesn't have
        far_id, far_mask = '97.1', f'*@{nick("far")}.example'
        f.send(f'@for=2 :97 BANIDK {near_id}', f'@for=2 :97 BAN {far_id},{now}')
        got = f.read(1.5)
        info = find(got, lambda l: cmd_of(l) == 'BANINFO' and
                    params_of(l)[0] == near_id)
        assert info and 'for' not in tags_of(info[0]), f'no BANINFO: {got}'
        assert f'@for=97 :2 BANIDK {far_id}' in got, f'no BANIDK: {got}'

        # and sends it. e.test gets it from c.test.
        f.send(f'@added={now};aserver=far.test;auser=far.test;duration=3600;'
               f'expires={now + 3600};modified={now} '
               f':97 BANINFO {far_id} kline {far_mask} :from far.test')
        assert oe.wait(far_mask, 5), "far.test's ban didn't reach e.test"
    finally:
        f.close()

@test
def jelp_accounts_sync_across_a_server_without_account():
    # the same for accounts. relay1.test's link allows them over plaintext.
    need_e()
    c, act = c_new_account('fa')
    eo = oper('fae', E_PORT)
    r = Relay(C_PORT, 'relay1.test', '7')
    try:
        assert r.ready, f'not linked to c.test: {r.log}'
        r.read(1.5)
        now = int(time.time())
        r.send(f':7 BURST {now}', ':7 FWD',
               f':7 SID 77 far7.test 22.00 13.40 {now} :handles accounts',
               ':77 FWD ' + ' '.join(ACCT_FWD),
               f':7 ENDBURST {now}')
        got = r.read(2)
        acct = find(got, lambda l: cmd_of(l) == 'ACCT')
        assert acct and all(l.startswith('@for=77 :2 ACCT ') for l in acct), \
            f'ACCT for far7.test: {acct}'
        names = [i.split(',')[0] for l in acct for i in params_of(l)]
        assert act.lower() in names, f'{act} not in {names}'

        # far7.test has one c.test doesn't, which e.test gets from c.test
        far_act = nick('farac').lower()
        r.send(f'@for=2 :77 ACCT {far_act},{now},{now}')
        assert f'@for=77 :2 ACCTIDK {far_act}' in r.read(1.5), \
            f'no ACCTIDK: {r.log[-5:]}'
        r.send(f'@added={now};hash=x;ip=192.0.2.1;modified={now};'
               f'origin=far7.test :77 ACCTINFO {far_act}')
        end, ls = time.time() + 5, []
        while time.time() < end:
            ls = said(eo, f'ACCOUNTS SHOW {far_act}', 'End of account')
            if find(ls, lambda l: l.endswith(' on far7.test')):
                break
            time.sleep(0.5)
        assert find(ls, lambda l: l.startswith('Registered: ') and
                    l.endswith(' on far7.test')), f'not on e.test: {ls}'
    finally:
        r.close()
        c.send('QUIT')
