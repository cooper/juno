# RPL_ISUPPORT: its tokens, draft/extended-isupport and draft/ICON.
from lib.harness import *
from lib.common import *

@test
def isupport_tokens():
    c = client('isup', caps=[])
    c.send('VERSION')
    lines = c.read(1)
    toks = set()
    for l in find(lines, lambda l: ' 005 ' in l):
        toks.update(t.split('=')[0] for t in strip_tags(l).split(' :')[0].split()[3:])
    for t in ['UTF8ONLY', 'BOT']:
        assert t in toks, f'{t} missing from ISUPPORT: {sorted(toks)}'

EI = 'draft/extended-isupport'

# the 005s in lines. if batched, each must be in a draft/isupport batch which
# has nothing else in it; otherwise, none may be.
def isupport_lines(lines, batched):
    isup = find(lines, lambda l: cmd_of(l) == '005')
    assert isup, f'no 005: {lines}'
    if not batched:
        assert not find(lines, lambda l: 'draft/isupport' in l), \
            f'draft/isupport batch sent: {lines}'
        assert not find(isup, lambda l: 'batch' in tags_of(l)), \
            f'005 in a batch: {isup}'
        return isup
    open_ = {}
    for l in lines:
        c, p, ref = cmd_of(l), params_of(l), tags_of(l).get('batch')
        if c == 'BATCH' and p[0][0] == '+' and p[1:2] == ['draft/isupport']:
            open_[p[0][1:]] = 0
        elif c == 'BATCH' and p[0][0] == '-' and p[0][1:] in open_:
            assert open_.pop(p[0][1:]), f'empty draft/isupport batch: {lines}'
        elif ref in open_:
            assert c == '005', f'{c} in a draft/isupport batch: {l}'
            open_[ref] += 1
        else:
            assert c != '005', f'005 outside a draft/isupport batch: {l}'
    assert not open_, f'draft/isupport batch not ended: {lines}'
    return isup

def isupport_toks(isup):
    toks = {}
    for l in isup:
        for t in params_of(l)[1:-1]:
            k, _, v = t.partition('=')
            toks[k] = v
    return toks

# a connection which requests caps (one CAP REQ each), sends ISUPPORT, and
# then registers. returns its nick and what it read before and after NICK.
def isupport_prereg(*reqs):
    s, n = raw(), nick('ip')
    s.sendall(b'CAP LS 302\r\n')
    for r in reqs:
        s.sendall(f'CAP REQ :{r}\r\n'.encode())
    acks = find(raw_read(s, 0.8), lambda l: ' ACK ' in l)
    assert len(acks) == len(reqs), f'not acknowledged: {reqs}'
    s.sendall(b'ISUPPORT\r\n')
    before = raw_read(s, 1)
    s.sendall(f'NICK {n}\r\nUSER u 0 * :r\r\nCAP END\r\n'.encode())
    after = raw_read(s, 2)
    s.close()
    return n, before, after

@test
def isupport_command():
    assert EI in CAPS, f'{EI} not offered: {sorted(CAPS)}'
    for caps, batched in (([], False), (['batch'], False), ([EI], False),
                          (['batch', EI], True)):
        c = client('ic', A, caps=caps)
        assert c.acked == caps, f'not acknowledged: {caps}'

        # at registration, in reply to ISUPPORT, and with VERSION
        reg = isupport_toks(isupport_lines(c.log, batched))
        assert 'CHANLIMIT' in reg and 'NETWORK' in reg, f'{caps}: {reg}'
        c.send('ISUPPORT')
        isup = isupport_lines(c.read(1), batched)
        assert isupport_toks(isup) == reg, f'{caps}: ISUPPORT differs'
        assert all(params_of(l)[0] == c.nick for l in isup), isup
        c.send('VERSION')
        isupport_lines(c.read(1), batched)

@test
def isupport_before_registration():
    # in either order, and with the caps in separate requests
    for reqs, batched in (([EI], False), (['batch', EI], True),
                          ([EI, 'batch'], True)):
        n, before, after = isupport_prereg(*reqs)
        isup = isupport_lines(before, batched)
        assert all(params_of(l)[0] == '*' for l in isup), isup
        early = isupport_toks(isup)
        assert 'NETWORK' in early and 'NICKLEN' in early, f'{reqs}: {early}'

        # the class isn't known yet, so CHANLIMIT and MONITOR come at
        # registration, with the rest of the list
        assert 'CHANLIMIT' not in early and 'MONITOR' not in early, early
        assert find(after, lambda l: cmd_of(l) == '001'), f'no 001: {after}'
        isup = isupport_lines(after, batched)
        assert all(params_of(l)[0] == n for l in isup), isup
        full = isupport_toks(isup)
        assert 'CHANLIMIT' in full and 'MONITOR' in full, f'{reqs}: {full}'
        assert set(early) <= set(full), f'missing: {set(early) - set(full)}'

@test
def isupport_before_registration_needs_cap():
    s = raw()
    s.sendall(b'CAP LS 302\r\nCAP REQ :batch\r\nISUPPORT\r\n')
    lines = raw_read(s, 1)
    s.close()
    assert not find(lines, lambda l: cmd_of(l) == '005'), f'005 sent: {lines}'
    assert find(lines, lambda l: cmd_of(l) == '421' and 'ISUPPORT' in l), \
        f'no 421: {lines}'

@test
def isupport_labeled():
    # the draft/isupport batch is nested in the labeled-response batch
    c = client('il', A, caps=['batch', EI, 'labeled-response', 'message-tags'])
    c.send('@label=isup ISUPPORT')
    lines = c.read(1)
    isupport_lines(lines, True)
    start = find(lines, lambda l: tags_of(l).get('label') == 'isup')
    assert start and 'labeled-response' in start[0], f'not labeled: {lines}'
    ref = params_of(start[0])[0][1:]
    inner = find(lines, lambda l: 'draft/isupport' in l)
    assert inner and tags_of(inner[0]).get('batch') == ref, \
        f'not nested: {lines}'

# the values of an ISUPPORT token that c sees in 005 after VERSION
def isupport_values(c, token):
    mark = len(c.log)
    c.send('VERSION')
    c.wait(' 005 ')
    c.read(0.5)
    return [t.split('=', 1)[1] if '=' in t else ''
            for l in find(c.log[mark:], lambda l: ' 005 ' in l)
            for t in strip_tags(l).split(' :')[0].split()[3:]
            if t.split('=', 1)[0] == token]

# b.test's [ server ] icon is set with CONFSET, which b.test doesn't save
@test
def icon_isupport():
    o = oper('ic', B)
    assert isupport_values(o, 'draft/ICON') == [], 'advertised without icon'
    def set_icon(value):
        o.send(f'CONFSET b.test server/icon :{value}')
        assert wait_for(o, lambda l: 'Set [ server ] icon' in l), \
            f'no reply to CONFSET {value}'
    try:
        url = 'https://example.org/icon.png?size={size}'
        set_icon(f'"{url}"')
        vals = isupport_values(o, 'draft/ICON')
        assert vals == [url], f'draft/ICON is {vals}'

        # not a URL: left out
        set_icon('"not a url"')
        vals = isupport_values(o, 'draft/ICON')
        assert vals == [], f'bad icon advertised: {vals}'
    finally:
        o.send('CONFDEL b.test server/icon')
        wait_for(o, lambda l: 'Set [ server ] icon' in l)
    assert isupport_values(o, 'draft/ICON') == [], 'advertised after CONFDEL'
