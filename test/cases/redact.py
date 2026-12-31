# draft/message-redaction.
from lib.harness import *
from lib.common import *

RC = 'draft/message-redaction'

RCAPS = ALL + [RC]

def redacts(ls):
    return find(ls, lambda l: cmd_of(l) == 'REDACT')

# send a line and return the msgid of its echo
def sent_msgid(c, line):
    c.send(line)
    word = line.split(' ')[1] if line.startswith('@') else line.split(' ')[0]
    l = wait_for(c, lambda l: cmd_of(l) == word)
    assert l and tags_of(l).get('msgid'), f'no echo of {line!r}: {l}'
    return tags_of(l)['msgid']

# a channel where o (on b.test) is the chanop, with a member and a client
# without the capability on each server
def redact_channel():
    o = client('ro', B, caps=RCAPS)
    a = client('ra', A, caps=RCAPS)
    x = client('rx', A, caps=ALL)
    c = client('rc', B, caps=RCAPS)
    d = client('rd', B, caps=ALL)
    ch = f'#rd{next(_n)}'
    join(ch, o)
    join(ch, a, x, c, d)
    return ch, o, a, x, c, d

@test
def redact_own_messages():
    assert RC in CAPS, f'{RC} not offered: {sorted(CAPS)}'
    ch, o, a, x, c, d = redact_channel()
    for line in (f'PRIVMSG {ch} :oops', f'NOTICE {ch} :oops',
                 f'@+draft/react=x TAGMSG {ch}'):
        msgid = sent_msgid(a, line)
        drain(o, x, c, d, t=0.3)
        a.send(f'REDACT {ch} {msgid} :my bad')
        la, lo, lx, lc, ld = drain(a, o, x, c, d, t=1.2)
        for who, ls in (('self', la), ('chanop', lo), ('remote', lc)):
            r = redacts(ls)
            assert r and strip_tags(r[0]).startswith(f':{a.nick}!'), f'{who}: {ls}'
            assert params_of(r[0]) == [ch, msgid, 'my bad'], f'{who}: {r}'
        assert not redacts(lx) and not redacts(ld), f'sent without the cap: {lx} {ld}'

    # a private message to a user on the other server, without a reason
    msgid = sent_msgid(a, f'PRIVMSG {c.nick} :psst')
    a.send(f'REDACT {c.nick} {msgid}')
    la, lc = drain(a, c, t=1.2)
    r = redacts(lc)
    assert r and params_of(r[0]) == [c.nick, msgid], f'remote target: {lc}'
    assert redacts(la), f'no REDACT back: {la}'

    # it's gone now
    a.send(f'REDACT {c.nick} {msgid}')
    assert wait_for(a, lambda l: 'FAIL REDACT UNKNOWN_MSGID' in l), 'redacted twice'

@test
def redact_by_chanop_on_other_server():
    ch, o, a, x, c, d = redact_channel()
    msgid = sent_msgid(a, f'PRIVMSG {ch} :spam')
    time.sleep(5)
    o.send(f'REDACT {ch} {msgid} spam')
    la, lo, lx, lc, ld = drain(a, o, x, c, d, t=1.2)
    for who, ls in (('author', la), ('chanop', lo), ('member', lc)):
        r = redacts(ls)
        assert r and strip_tags(r[0]).startswith(f':{o.nick}!'), f'{who}: {ls}'
        assert params_of(r[0]) == [ch, msgid, 'spam'], f'{who}: {r}'
    assert not redacts(lx) and not redacts(ld), f'sent without the cap: {lx} {ld}'

@test
def redact_forbidden():
    ch, o, a, x, c, d = redact_channel()
    msgid = sent_msgid(a, f'PRIVMSG {ch} :mine')
    c.send(f'REDACT {ch} {msgid}')
    l = wait_for(c, lambda l: 'FAIL REDACT' in l)
    assert l and params_of(l)[:4] == ['REDACT', 'REDACT_FORBIDDEN', ch, msgid], l

    # the recipient of a private message can't redact it either
    msgid = sent_msgid(a, f'PRIVMSG {c.nick} :mine too')
    c.send(f'REDACT {c.nick} {msgid}')
    l = wait_for(c, lambda l: 'FAIL REDACT' in l)
    assert l and params_of(l)[:4] == ['REDACT', 'REDACT_FORBIDDEN', c.nick, msgid], l
    ls = drain(a, o, x, d)
    assert not any(redacts(l) for l in ls), f'REDACT sent anyway: {ls}'

@test
def redact_window_expired():
    ch, o, a, x, c, d = redact_channel()
    msgid = sent_msgid(a, f'PRIVMSG {ch} :old news')
    time.sleep(5)
    a.send(f'REDACT {ch} {msgid}')
    l = wait_for(a, lambda l: 'FAIL REDACT' in l)
    assert l and params_of(l)[:5] == \
        ['REDACT', 'REDACT_WINDOW_EXPIRED', ch, msgid, '4'], l
    ls = drain(o, x, c, d)
    assert not any(redacts(l) for l in ls), f'REDACT sent anyway: {ls}'

@test
def redact_unknown_msgid_and_target():
    ch, o, a, x, c, d = redact_channel()
    a.send(f'REDACT {ch} no-such-msgid')
    l = wait_for(a, lambda l: 'FAIL REDACT' in l)
    assert l and params_of(l)[:4] == ['REDACT', 'UNKNOWN_MSGID', ch, 'no-such-msgid'], l

    # someone outside the channel isn't told that the message exists
    msgid = sent_msgid(a, f'PRIVMSG {ch} :members only')
    e = client('re', A, caps=RCAPS)
    e.send(f'REDACT {ch} {msgid}')
    l = wait_for(e, lambda l: 'FAIL REDACT' in l)
    assert l and params_of(l)[1] == 'UNKNOWN_MSGID', l

    # nor is a message found under the wrong target
    a.send(f'REDACT {c.nick} {msgid}')
    l = wait_for(a, lambda l: 'FAIL REDACT' in l)
    assert l and params_of(l)[1] == 'UNKNOWN_MSGID', l

    a.send(f'REDACT #nowhere{next(_n)} {msgid}')
    l = wait_for(a, lambda l: 'FAIL REDACT' in l)
    assert l and params_of(l)[1] == 'INVALID_TARGET', l
    ls = drain(o, x, c, d)
    assert not any(redacts(l) for l in ls), f'REDACT sent anyway: {ls}'

    # without the capability, there's no such command
    x.send(f'REDACT {ch} {msgid}')
    assert wait_for(x, lambda l: ' 421 ' in l and 'REDACT' in l), 'no 421'
