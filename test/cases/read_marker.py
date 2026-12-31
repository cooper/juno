# draft/read-marker: MARKREAD. a.test and b.test keep read markers in memory.
# c.test has the accounts, so it keeps theirs in its database; e.test hears about
# them over JELP.
from lib.harness import *
from lib.common import *
from lib.accounts import *

LAST = True   # the last test restarts e.test

RM = 'draft/read-marker'

def markread(c, target, t=5):
    return wait_for(c, lambda l: cmd_of(l) == 'MARKREAD' and
                    params_of(l)[0] == target, t)

def markread_fail(c, code):
    return wait_for(c, lambda l: cmd_of(l) == 'FAIL' and
                    params_of(l)[:2] == ['MARKREAD', code])

# a client with read-marker logged in to an account with SASL
def rm_logged_in(base, port, act, password='hunter2hunter2'):
    c = client(base, port, caps=['sasl', RM])
    assert RM in c.acked, f'no {RM} on {port}'
    c.send('AUTHENTICATE PLAIN')
    c.wait('AUTHENTICATE +')
    c.send('AUTHENTICATE ' + b64(f'\0{act}\0{password}'))
    c.wait(' 903 ')
    return c

@test
def read_marker_get_and_set():
    c = client('rm', caps=[RM])
    assert RM in c.acked, f'{RM} not offered'
    other = client('rm', caps=[RM])

    c.send('MARKREAD')
    assert markread_fail(c, 'NEED_MORE_PARAMS'), 'no NEED_MORE_PARAMS'

    # nothing yet
    c.send('MARKREAD #rm-get')
    l = markread(c, '#rm-get')
    assert l and params_of(l) == ['#rm-get', '*'], f'get with nothing: {l}'

    # set, then get
    ts = 'timestamp=2026-01-02T03:04:05.678Z'
    c.send(f'MARKREAD #rm-get {ts}')
    l = markread(c, '#rm-get')
    assert l and params_of(l) == ['#rm-get', ts], f'set: {l}'
    c.send('MARKREAD #RM-GET')
    l = markread(c, '#RM-GET')
    assert l and params_of(l) == ['#RM-GET', ts], f'get: {l}'

    # a nick works too
    c.send(f'MARKREAD {other.nick} {ts}')
    l = markread(c, other.nick)
    assert l and params_of(l)[1] == ts, f'set for a nick: {l}'

    # it doesn't go backwards, or stay put: the stored one comes back
    for older in ('timestamp=2025-12-31T23:59:59.999Z', ts):
        c.send(f'MARKREAD #rm-get {older}')
        l = markread(c, '#rm-get')
        assert l and params_of(l) == ['#rm-get', ts], f'set {older}: {l}'

    # the future is now
    c.send('MARKREAD #rm-get timestamp=2999-01-01T00:00:00.000Z')
    l = markread(c, '#rm-get')
    assert l and params_of(l)[1].startswith('timestamp=20') and \
        not params_of(l)[1].startswith('timestamp=2999'), f'future: {l}'

    # nonsense
    for bad in ('#rm-get *', '#rm-get bogus',
                '#rm-get timestamp=2026-13-01T00:00:00.000Z', ',bad'):
        c.send(f'MARKREAD {bad}')
        assert markread_fail(c, 'INVALID_PARAMS'), f'MARKREAD {bad} accepted'

    # not logged in, so nobody else hears about it or has it
    assert not find(other.read(1), lambda l: cmd_of(l) == 'MARKREAD'), \
        'another client heard about it'
    other.send('MARKREAD #rm-get')
    l = markread(other, '#rm-get')
    assert l and params_of(l)[1] == '*', f"another client's: {l}"

@test
def read_marker_on_join():
    c = client('rj', caps=[RM])
    plain = client('rj', caps=[])
    ts = 'timestamp=2026-02-03T04:05:06.789Z'
    c.send(f'MARKREAD #rm-join {ts}')
    assert markread(c, '#rm-join'), 'not set'

    # after the JOIN, before RPL_ENDOFNAMES
    for chan, want in (('#rm-join', ts), ('#rm-join-none', '*')):
        mark = len(c.log)
        c.send(f'JOIN {chan}')
        c.wait(' 366 ')
        ls = c.log[mark:]
        j = [i for i, l in enumerate(ls) if cmd_of(l) == 'JOIN']
        m = [i for i, l in enumerate(ls) if cmd_of(l) == 'MARKREAD']
        e = [i for i, l in enumerate(ls) if cmd_of(l) == '366']
        assert j and m and j[0] < m[0] < e[0], f'order on JOIN {chan}: {ls}'
        assert params_of(ls[m[0]]) == [chan, want], ls[m[0]]

    # nothing without the capability
    plain.send('JOIN #rm-join')
    plain.wait(' 366 ')
    assert not find(plain.log, lambda l: cmd_of(l) == 'MARKREAD'), plain.log

@test
def read_marker_shared_by_account():
    need_e()
    reg = client('rs', C_PORT, caps=['draft/account-registration', RM])
    act = nick('rs')
    reg.send(f'REGISTER {act} * hunter2hunter2')
    reg.wait(' 900 ', t=8)
    c2 = rm_logged_in('rs', C_PORT, act)
    e1 = rm_logged_in('rs', E_PORT, act)
    stranger = client('rs', C_PORT, caps=[RM])
    drain(reg, c2, e1, stranger)

    # set on c.test: everyone on the account hears it, on both servers
    ts1 = 'timestamp=2026-03-04T05:06:07.100Z'
    reg.send(f'MARKREAD #rm-share {ts1}')
    for x in (reg, c2, e1):
        l = markread(x, '#rm-share')
        assert l and params_of(l)[1] == ts1, f'{x.nick} on set from c.test: {l}'

    # set on e.test: back the other way
    ts2 = 'timestamp=2026-03-04T05:06:07.200Z'
    e1.send(f'MARKREAD #rm-share {ts2}')
    for x in (e1, reg, c2):
        l = markread(x, '#rm-share')
        assert l and params_of(l)[1] == ts2, f'{x.nick} on set from e.test: {l}'

    # an old one from e.test doesn't move it, and nobody else hears of it
    drain(reg, c2)
    e1.send(f'MARKREAD #rm-share {ts1}')
    l = markread(e1, '#rm-share')
    assert l and params_of(l)[1] == ts2, f'old one from e.test: {l}'
    for x in (reg, c2):
        assert not find(x.read(1), lambda l: cmd_of(l) == 'MARKREAD'), \
            f'{x.nick} heard about an old one'

    # someone else doesn't hear any of it
    assert not find(stranger.read(0.5), lambda l: cmd_of(l) == 'MARKREAD'), \
        'another account heard about it'

    # clients that log in later have it when they join, on either server.
    # c.test has it in its database; e.test gets it before the login.
    for port in (C_PORT, E_PORT):
        late = rm_logged_in('rs', port, act)
        mark = len(late.log)
        late.send('JOIN #rm-share')
        late.wait(' 366 ')
        l = find(late.log[mark:], lambda l: cmd_of(l) == 'MARKREAD')
        assert l and params_of(l[0]) == ['#rm-share', ts2], \
            f'on JOIN after logging in on {port}: {late.log[mark:]}'

@test
def read_marker_sent_before_remote_login():
    # e.test forgets everything when it restarts. c.test sends a client's
    # markers to it just before the client logs in there.
    need_e()
    reg = client('rr', C_PORT, caps=['draft/account-registration', RM])
    act = nick('rr')
    reg.send(f'REGISTER {act} * hunter2hunter2')
    reg.wait(' 900 ', t=8)
    ts = 'timestamp=2026-04-05T06:07:08.900Z'
    reg.send(f'MARKREAD #rm-restart {ts}')
    assert markread(reg, '#rm-restart'), 'not set'

    restart_c('e', E_PORT)
    end = time.time() + 30
    while time.time() < end and not linked(C_PORT, 'e.test'):
        time.sleep(1)

    e = rm_logged_in('rr', E_PORT, act)
    mark = len(e.log)
    e.send('JOIN #rm-restart')
    e.wait(' 366 ')
    l = find(e.log[mark:], lambda l: cmd_of(l) == 'MARKREAD')
    assert l and params_of(l[0]) == ['#rm-restart', ts], \
        f'on JOIN on e.test after its restart: {e.log[mark:]}'
