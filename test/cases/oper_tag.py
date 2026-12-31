# draft/oper-tag.
from lib.harness import *
from lib.common import *
from lib.accounts import *

OPER_TAG = ['message-tags', 'draft/oper-tag']

# the draft/oper tag on the first line c got after mark (an index into its log)
# which pred matches: None if there is no tag, '' if it has no value
def oper_tag_on(c, pred, mark):
    end = time.time() + 5
    while time.time() < end:
        got = find(c.log[mark:], pred)
        if got:
            return tags_of(got[0]).get('draft/oper')
        c.read(0.3)
    assert False, f'{c.nick}: nothing matched; log tail: {c.log[-5:]}'

def source_nick(line):
    return strip_tags(line).split(' ')[0][1:].split('!')[0]

def privmsg_from(n):
    return lambda l: cmd_of(l) == 'PRIVMSG' and source_nick(l) == n

# set [ users ] oper_tag on b.test, which doesn't save it to its file
def b_oper_tag(o, value):
    o.send(f'CONFSET b.test users/oper_tag :{value}')
    l = wait_for(o, lambda l: 'Set [ users ] oper_tag' in l and '<b.test>' in l)
    assert l, f'no reply to CONFSET oper_tag {value}'

@test
def oper_tag():
    o = oper('ot')
    la = client('ola', A, caps=OPER_TAG)            # a.test, oper_tag = on
    nb = client('onb', B, caps=OPER_TAG)            # b.test, not an oper
    ob = client('oob', B, caps=OPER_TAG)            # b.test, an oper
    ob.send('OPER admin test')
    ob.wait('You are now subscribed to')
    plain = client('opl', A, caps=['message-tags'])  # no draft/oper-tag
    u = client('ou', A, caps=[])                    # not an oper
    sv = services6()
    try:
        # log the oper in, so the tag can have a value
        sv.send(f':9SV ENCAP * SU {sv.uid(o.nick)} opacct')
        time.sleep(1)
        assert whois_account(la, o.nick), 'oper not logged in'

        # the draft/oper tag each client sees on a PRIVMSG from the oper
        def sent(*cs):
            marks = [len(c.log) for c in cs]
            for c in cs:
                o.send(f'PRIVMSG {c.nick} :hi')
            return [oper_tag_on(c, privmsg_from(o.nick), m)
                    for c, m in zip(cs, marks)]

        # by default, the tag has no value, from a local or remote oper
        assert sent(la, nb, ob) == ['', '', ''], 'default'
        assert sent(plain) == [None], 'sent without draft/oper-tag'

        # not from users who aren't opers
        mark = len(la.log)
        u.send(f'PRIVMSG {la.nick} :hi')
        assert oper_tag_on(la, privmsg_from(u.nick), mark) is None, \
            'from a non-oper'

        # on other commands too
        ch = f'#opertag{next(_n)}'
        join(ch, la)
        mark = len(la.log)
        o.send(f'JOIN {ch}')
        assert oper_tag_on(la, lambda l: cmd_of(l) == 'JOIN' and
                           source_nick(l) == o.nick, mark) == '', \
            'JOIN not tagged'

        # 'opers': the account, only for opers
        b_oper_tag(o, '"opers"')
        assert sent(nb, ob) == ['', 'opacct'], "'opers'"

        # 'all': the account, for everyone
        b_oper_tag(o, '"all"')
        assert sent(nb, ob) == ['opacct', 'opacct'], "'all'"

        # off: no tag at all
        b_oper_tag(o, 'off')
        assert sent(nb, ob) == [None, None], 'off'
    finally:
        b_oper_tag(o, 'on')
        sv.close()

@test
def oper_tag_from_ts6():
    la = client('otl', A, caps=OPER_TAG)
    f6 = Fake6()
    assert f6.ready, f'TS6 link failed: {f6.log}'
    try:
        n, m = nick('oto'), nick('otu')
        ou, uu = '9ZZAAAAOT', '9ZZAAAAOU'
        now = int(time.time())
        to, mark = f6.uid(la.nick), len(la.log)
        f6.send(f':9ZZ EUID {n} 1 {now} +io u fake.host 0 {ou} fake.host * :o',
                f':9ZZ EUID {m} 1 {now} +i u fake.host 0 {uu} fake.host * :u',
                f':{ou} PRIVMSG {to} :hi',
                f':{uu} PRIVMSG {to} :hi')
        assert oper_tag_on(la, privmsg_from(n), mark) == '', \
            'TS6 oper not tagged'
        assert oper_tag_on(la, privmsg_from(m), mark) is None, \
            'TS6 non-oper tagged'
    finally:
        f6.close()
