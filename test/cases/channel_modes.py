# Channel modes: no colors, op-moderated, key, invite only, limit; and no-implicit-names on JOIN.
from lib.harness import *
from lib.common import *

COLORED = '\x0304,01red\x03 \x02bold\x02 \x0fplain'     # +c leaves 'red bold plain'

def msgid_time(line):
    t = tags_of(line)
    return t.get('msgid'), t.get('time')

@test
def nocolor_strips_for_remote_members():
    # the sender's server strips the colors (+c), and other servers deliver
    # the text as it was stripped. every copy has the same msgid and time.
    a = client('na', A, caps=ALL)
    m = client('nm', A, caps=[])
    b = client('nb', B, caps=ALL)
    ch = f'#nc{next(_n)}'
    join(ch, a)
    join(ch, m, b)
    a.send(f'MODE {ch} +c')
    b.wait(f'MODE {ch} +c')
    for cmd, frm, to in (('PRIVMSG', a, b), ('PRIVMSG', b, a),
                         ('NOTICE', a, b)):
        frm.send(f'{cmd} {ch} :{COLORED}')
        got = {c: c.wait(f' {cmd} {ch} :') for c in (a, m, b)}
        for c, l in got.items():
            assert params_of(l)[1] == 'red bold plain', \
                f'{cmd} from {frm.nick}: {c.nick} got {l!r}'
        echo, copy = got[frm], got[to]
        assert msgid_time(echo)[0] and msgid_time(echo) == msgid_time(copy), \
            (echo, copy)

@test
def nocolor_strips_for_ts6_servers():
    # TS6 servers get the stripped text too
    a = client('nt', A, caps=[])
    f6 = Fake6()
    try:
        assert f6.ready, f'TS6 link failed: {f6.log}'
        ch = f'#nt{next(_n)}'
        join(ch, a)
        a.send(f'MODE {ch} +c')
        l = f6.wait(lambda l: cmd_of(l) == 'TMODE' and params_of(l)[1:] == [ch, '+c'])
        assert l, f'no TMODE +c: {f6.log[-5:]}'

        # a member on fake6.test. it joins with the channel's TS, so a.test
        # keeps its modes.
        n, now = nick('ncts'), int(time.time())
        f6.send(f':9ZZ EUID {n} 1 {now} +i u fake.host 127.0.0.9 9ZZNOC001 * * :Fake',
                f':9ZZ SJOIN {params_of(l)[0]} {ch} + :9ZZNOC001')
        a.wait(f'{n}!u@fake.host JOIN {ch}')
        a.send(f'PRIVMSG {ch} :{COLORED}')
        l = f6.wait(lambda l: cmd_of(l) == 'PRIVMSG' and params_of(l)[0] == ch)
        assert l and params_of(l)[1] == 'red bold plain', f'fake6.test got {l!r}'
    finally:
        f6.close()

@test
def opmoderated_relayed_to_remote_ops():
    # a message blocked by +m in a +z channel reaches the ops on other servers,
    # with the msgid and time of the sender's copy, and no one else
    o = client('zo', B, caps=ALL)
    u = client('zu', A, caps=ALL)
    r = client('zr', B, caps=[])
    ch = f'#z{next(_n)}'
    join(ch, o)
    join(ch, u, r)
    o.send(f'MODE {ch} +mz')
    u.wait(f'MODE {ch} +mz')
    u.send(f'PRIVMSG {ch} :held')
    echo, copy = u.wait(f' PRIVMSG {ch} :held'), o.wait(f' PRIVMSG {ch} :held')
    assert msgid_time(echo)[0] and msgid_time(echo) == msgid_time(copy), \
        (echo, copy)
    lr = r.read(0.5)
    assert not find(lr, lambda l: 'held' in l), f'sent to a non-op: {lr}'

@test
def channel_key_refuses_wrong_key():
    op = client('ko', A)
    u = client('ku', A)
    ch = f'#key{next(_n)}'
    join(ch, op)
    op.send(f'MODE {ch} +k sesame')
    op.wait(f'MODE {ch} +k ')
    for key in ('', ' wrong'):
        u.send(f'JOIN {ch}{key}')
        l = wait_for(u, lambda l: cmd_of(l) in ('JOIN', '475', '481'))
        assert l and cmd_of(l) == '475', \
            f'JOIN {ch}{key}: want ERR_BADCHANNELKEY (475), got {l}'
    u.send(f'JOIN {ch} sesame')
    l = wait_for(u, lambda l: cmd_of(l) in ('JOIN', '475'))
    assert l and cmd_of(l) == 'JOIN', f'right key refused: {l}'

@test
def channel_keys_match_channels_in_order():
    # JOIN #a,#b,#c keyA,keyB: each key goes with the channel in the same
    # position, and a channel past the end of the key list gets no key.
    op = client('kmo', A)
    u = client('kmu', A)
    a, b, c = (f'#keys{next(_n)}' for _ in range(3))
    join(a, op)
    join(b, op)
    join(c, op)
    op.send(f'MODE {a} +k alpha')
    op.wait(f'MODE {a} +k ')
    op.send(f'MODE {b} +k beta')
    op.wait(f'MODE {b} +k ')
    u.send(f'JOIN {a},{b},{c} alpha,beta')
    got = {}
    end = time.time() + 5
    while len(got) < 3 and time.time() < end:
        for l in u.read(0.3):
            if cmd_of(l) in ('JOIN', '475'):
                p = params_of(l)
                got[p[0] if cmd_of(l) == 'JOIN' else p[1]] = cmd_of(l)
    assert got == {a: 'JOIN', b: 'JOIN', c: 'JOIN'}, \
        f'want all three joined, got {got}'

@test
def invite_only_refuses_uninvited():
    op = client('io', A, caps=[])
    u = client('iu', A, caps=[])
    ch = '#io' + str(next(_n))
    join(ch, op)
    op.send(f'MODE {ch} +i')
    op.wait(f'MODE {ch} +i')
    u.send(f'JOIN {ch}')
    l = wait_for(u, lambda l: cmd_of(l) in ('JOIN', '472', '473'))
    assert l and cmd_of(l) == '473', \
        f'want ERR_INVITEONLYCHAN (473), got {l}'
    op.send(f'INVITE {u.nick} {ch}')
    u.wait(' INVITE ')
    u.send(f'JOIN {ch}')
    l = wait_for(u, lambda l: cmd_of(l) in ('JOIN', '473'))
    assert l and cmd_of(l) == 'JOIN', f'invited user refused: {l}'

@test
def no_implicit_names_on_join():
    assert 'no-implicit-names' in CAPS, f'not advertised; LS={sorted(CAPS)}'
    p = client('np', A, caps=[])
    q = client('nq', A, caps=['no-implicit-names'])
    assert q.acked == ['no-implicit-names'], f'not ACKed: {q.acked}'
    ch = f'#nin{next(_n)}'

    # without the cap, JOIN still gets 353/366
    p.send(f'JOIN {ch}')
    p.wait(' 366 ')
    assert find(p.log, lambda l: cmd_of(l) == '353' and ch in l), \
        'no 353 without the cap'
    p.send(f'TOPIC {ch} :nin topic')
    drain(p)

    # with it, JOIN and the topic, but no 353/366
    pos = len(q.log)
    q.send(f'JOIN {ch}')
    q.wait(' 332 ')
    q.read(1.5)
    got = q.log[pos:]
    assert find(got, lambda l: cmd_of(l) == 'JOIN' and ch in l), \
        f'no JOIN: {got}'
    assert not find(got, lambda l: cmd_of(l) in ('353', '366')), \
        f'implicit NAMES sent: {got}'

    # an explicit NAMES still works
    pos = len(q.log)
    q.send(f'NAMES {ch}')
    q.wait(' 366 ')
    names = ' '.join(params_of(l)[-1] for l in q.log[pos:]
                     if cmd_of(l) == '353')
    listed = {n.lstrip('~&@%+') for n in names.split()}
    assert {p.nick, q.nick} <= listed, f'NAMES listed {names!r}'

# +l nan isn't a limit. it used to be set as NaN, and then no one could join.
@test
def limit_rejects_nan():
    op = client('ln', caps=[])
    ch = f'#ln{next(_n)}'
    join(ch, op)
    for bad in ('nan', 'NaN', '-5', 'x'):
        op.send(f'MODE {ch} +l {bad}')
    drain(op)
    modes = chan_state(op, ch)[0]
    assert modes and 'l' not in modes[0][1], f'limit set: {modes}'
    u = client('lu', caps=[])
    u.send(f'JOIN {ch}')
    l = wait_for(u, lambda l: ' 366 ' in l or ' 471 ' in l)
    assert l and ' 366 ' in l, f'could not join: {l}'

    # a real limit still works
    op.send(f'MODE {ch} +l 2')
    op.wait(f' MODE {ch} +l 2')
    v = client('lv', caps=[])
    v.send(f'JOIN {ch}')
    l = wait_for(v, lambda l: ' 366 ' in l or ' 471 ' in l)
    assert l and ' 471 ' in l, f'joined a full channel: {l}'
