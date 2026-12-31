# Capability negotiation (CAP LS, REQ, LIST, NEW, DEL).
from lib.harness import *
from lib.common import *

@test
def cap_ls_advertises_expected():
    want = ['message-tags', 'server-time', 'echo-message', 'account-tag',
            'batch', 'labeled-response', 'setname', 'standard-replies']
    missing = [w for w in want if w not in CAPS]
    assert not missing, f'missing caps {missing}; LS={sorted(CAPS)}'
    assert 'name' not in CAPS, 'bogus cap "name" advertised'

def cap_list(c):
    c.send('CAP LIST')
    l = c.wait(' LIST ')
    return set(l.split(' :', 1)[1].split())

@test
def cap_req_left_to_right():
    c = client('cl', A, caps=['multi-prefix'])
    c.send('CAP REQ :-echo-message echo-message')
    assert ' ACK ' in c.wait(' CAP ')
    assert 'echo-message' in cap_list(c), 'last instruction should win (enable)'
    c.send('CAP REQ :echo-message -echo-message')
    assert ' ACK ' in c.wait(' CAP ')
    assert 'echo-message' not in cap_list(c), 'last instruction should win (disable)'

@test
def cap_req_case_sensitive():
    c = client('cc', A, caps=[])
    c.send('CAP REQ :MULTI-PREFIX')
    l = c.wait(' CAP ')
    assert ' NAK ' in l, l
    assert 'multi-prefix' not in cap_list(c)

@test
def cap_invalid_subcommand_echoes_original():
    c = client('ci', A, caps=[])
    c.send('CAP FooBar')
    l = c.wait(' 410 ')
    assert ' FooBar ' in l, l

@test
def cap_ls_stores_highest_version():
    s = raw()
    s.sendall(b'CAP LS 301\r\n')
    raw_read(s, 0.6)
    s.sendall(b'CAP LS 302\r\nCAP LIST\r\n')
    lines = raw_read(s, 0.8)
    lst = find(lines, lambda l: ' LIST ' in l)
    assert lst and 'cap-notify' in lst[0], f'302 not stored: {lines}'

@test
def cap_after_registration_no_suspend():
    c = client('cs', A, caps=[])
    c.send('CAP LS 302')
    c.wait(' LS ')
    # the connection must keep working without CAP END
    assert alive(c)

@test
def cap_new_del_use_nick_and_reach_negotiating_clients():
    w = client('cw', A, caps=['setname'])         # CAP LS 302 => cap-notify
    o = client('co', A, caps=[])
    o.send('OPER admin test')
    o.wait(' 381 ')
    # a client still negotiating (no CAP END)
    s = raw()
    s.sendall(b'CAP LS 302\r\nNICK neg' + str(next(_n)).encode() + b'\r\nUSER u 0 * :r\r\n')
    raw_read(s, 0.8)
    try:
        o.send('MODUNLOAD Setname')
        lw = drain(w, t=1.5)[0]
        dels = find(lw, lambda l: ' DEL ' in l)
        assert dels, f'no CAP DEL: {lw}'
        assert params_of(dels[0])[0] == w.nick, f'CAP DEL target should be nick: {dels[0]}'
        assert 'setname' not in cap_list(w), 'setname still enabled after DEL'
        neg = raw_read(s, 0.5)
        assert find(neg, lambda l: ' DEL ' in l and 'setname' in l), f'negotiating client got no DEL: {neg}'
    finally:
        o.send('MODLOAD Setname')
    lw = drain(w, t=1.5)[0]
    new = find(lw, lambda l: ' NEW ' in l)
    assert new and params_of(new[0])[0] == w.nick and 'setname' in new[0], f'CAP NEW: {lw}'
    neg = raw_read(s, 0.5)
    assert find(neg, lambda l: ' NEW ' in l and 'setname' in l), f'negotiating client got no NEW: {neg}'

# the lines of a CAP LS or LIST reply, up to the one without *
def cap_reply(c, subcmd):
    lines, end = [], time.time() + 5
    while time.time() < end:
        for l in c.read(0.3):
            p = params_of(l)
            if cmd_of(l) == 'CAP' and p[1] == subcmd:
                lines.append(l)
                if len(p) == 3:     # no *
                    return lines
    raise Exception(f'{c.nick}: no end to CAP {subcmd}: {lines}')

# the caps in a CAP LS or LIST reply which had to be split
def split_caps(lines, subcmd):
    assert len(lines) > 1, f'CAP {subcmd} not split: {lines}'
    for l in lines:
        n = len(l.encode('utf-8', 'surrogateescape')) + 2
        assert n <= 512, f'CAP {subcmd} line is {n} bytes: {l}'
    caps = [t for l in lines for t in params_of(l)[-1].split()]
    dup = {t for t in caps if caps.count(t) > 1}
    assert not dup, f'CAP {subcmd} repeats {dup}: {lines}'
    return caps

@test
def cap_ls_and_list_split_long_replies():
    o = client('co', A, caps=[])
    o.send('OPER admin test')
    o.wait(' 381 ')
    o.send('MODLOAD CapTest')
    o.read(1.5)
    dummies = {f'juno.test/dummy-{n:02d}' for n in range(1, 41)}
    try:
        c = client('cx', A, caps=[])

        # 302: split, with values
        c.send('CAP LS 302')
        ls = dict(t.partition('=')[::2]
                  for t in split_caps(cap_reply(c, 'LS'), 'LS'))
        missing = dummies - set(ls)
        assert not missing, f'CAP LS is missing {sorted(missing)}'
        assert 'message-tags' in ls, f'CAP LS lost the real caps: {sorted(ls)}'
        assert ls['juno.test/dummy-10'] == 'value10' and \
            ls['juno.test/dummy-01'] == '', f'CAP LS values: {ls}'

        # before 302: one line, without values
        c.send('CAP LS')
        ls = cap_reply(c, 'LS')
        assert len(ls) == 1 and ' * ' not in ls[0], f'CAP LS without 302 split: {ls}'
        assert dummies <= set(params_of(ls[0])[-1].split()), \
            f'CAP LS without 302 is missing caps: {ls}'

        # LIST is split the same way
        names = sorted(dummies)
        for i in range(0, len(names), 10):
            c.send('CAP REQ :' + ' '.join(names[i:i + 10]))
            assert ' ACK ' in c.wait(' CAP '), f'REQ {names[i:i + 10]} refused'
        c.send('CAP LIST')
        got = set(split_caps(cap_reply(c, 'LIST'), 'LIST'))
        want = dummies | {'cap-notify'}
        assert got == want, f'CAP LIST: extra {got - want}, missing {want - got}'
    finally:
        o.send('MODUNLOAD CapTest')
        o.read(1.5)
    left = dummies & set(ls_caps())
    assert not left, f'CapTest caps still advertised after unload: {sorted(left)}'
