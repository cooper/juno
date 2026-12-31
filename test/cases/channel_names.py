# Which channel names are accepted, from clients and from other servers.
from lib.harness import *
from lib.common import *

@test
def channel_name_with_at_sign():
    a = client('ca', A, caps=[])
    b = client('cb', B, caps=[])
    ch = f'#at@chan{next(_n)}'
    join(ch, a, b)
    b.send(f'PRIVMSG {ch} :across')
    la = drain(a)[0]
    assert find(la, lambda l: cmd_of(l) == 'PRIVMSG' and 'across' in l), \
        f'message to a channel with @ not relayed: {la}'

# a user on a.test joins the name of a channel on b.test followed by a
# separator and '1'. b.test read the SJOIN for that as the channel itself with
# TS 1, and reset it.
def takeover_attempt(sep):
    op = client('to', B, caps=[])
    mem = client('tm', A, caps=[])
    atk = client('ta', A, caps=[])
    ch = f'#to{next(_n)}'
    join(ch, op)
    op.send(f'MODE {ch} +ik sekrit')
    op.send(f'INVITE {mem.nick} {ch}')
    mem.wait(' INVITE ')
    mem.send(f'JOIN {ch} sekrit')
    mem.wait(' 366 ')
    op.wait(f':{mem.nick}!')
    before = chan_state(op, ch), chan_state(mem, ch)
    assert mem.nick in before[0][2], f'{mem.nick} not in {ch}: {before[0]}'
    name = f'{ch}{sep}1'
    atk.send(f'JOIN :{name}')
    la = drain(atk, op, mem, t=1.2)[0]
    after = chan_state(op, ch), chan_state(mem, ch)
    assert after[0] == before[0], \
        f'{ch} changed on b.test: {before[0]} -> {after[0]}'
    assert after[1] == before[1], \
        f'{ch} changed on a.test: {before[1]} -> {after[1]}'
    assert find(la, lambda l: cmd_of(l) == '403' and f' {name} :' in l), \
        f'no ERR_NOSUCHCHANNEL: {la}'
    assert not find(la, lambda l: cmd_of(l) == 'JOIN'), f'joined: {la}'
    for c in (atk, op):
        assert not listed(c, name), f'{name!r} exists for {c.nick}'

@test
def space_in_channel_name_cannot_take_over():
    takeover_attempt(' ')

@test
def tab_in_channel_name_cannot_take_over():
    # the message parser splits on any whitespace, not just spaces
    takeover_attempt('\t')

@test
def channel_names_with_bad_characters_rejected():
    # BEL and whitespace are refused, and a comma still separates names. NUL
    # and CR are dropped from lines, and LF ends them, so they can't get into
    # a name either. other control characters, like bold and colours, are
    # allowed, as in charybdis.
    a = client('bc', A, caps=[])
    b = client('bd', B, caps=[])
    n = next(_n)
    bad = [f'#bc{n}{c}x' for c in '\x07 \t\x0b\x0c']
    ok = f'#ok{n}\x02\x03\x1fx'
    for name in bad:
        a.send(f'JOIN :{name}')
    a.send(f'JOIN :#nul{n}\x00x')
    a.send(f'JOIN :#cr{n}\rx')
    a.send(f'JOIN #ca{n},#cb{n}')
    a.send(f'JOIN {ok}')
    la = drain(a)[0]
    for name in bad:
        assert find(la, lambda l: cmd_of(l) == '403' and f' {name} :' in l), \
            f'no ERR_NOSUCHCHANNEL for {name!r}: {la}'
    joins = [params_of(l)[0] for l in la if cmd_of(l) == 'JOIN']
    assert joins == [f'#nul{n}x', f'#cr{n}x', f'#ca{n}', f'#cb{n}', ok], \
        f'joined {joins}'
    for c in (a, b):
        lines = list_lines(c)
        made = find(lines, lambda l: f'#bc{n}' in l or '\x00' in l or '\r' in l)
        assert not made, f'created for {c.nick}: {made}'
        assert find(lines, lambda l: f' {ok} ' in l), \
            f'{ok!r} not listed for {c.nick}: {lines}'

@test
def refused_join_leaves_no_empty_channel():
    # a user in max_channel (100) channels who joins one that doesn't exist
    # gets ERR_TOOMANYCHANNELS. the channel was created anyway and left empty:
    # it showed in LIST, and the next user to join it didn't get the channel
    # automodes (+q and +o).
    full = client('jf', A, caps=[])
    other = client('jo', A, caps=[])
    n = next(_n)
    names = [f'#jf{n}x{i}' for i in range(100)]
    for i in range(0, 100, 20):
        full.send('JOIN ' + ','.join(names[i:i + 20]))
    full.wait(f' 366 {full.nick} {names[-1]} ', t=15)
    ch = f'#jf{n}new'
    full.send(f'JOIN {ch}')
    la = drain(full)[0]
    assert find(la, lambda l: cmd_of(l) == '405' and f' {ch} :' in l), \
        f'no ERR_TOOMANYCHANNELS: {la}'
    assert not listed(other, ch), f'{ch} exists after the refused join'
    other.send(f'JOIN {ch}')
    other.wait(' 366 ')
    members = chan_state(other, ch)[2]
    assert members == [f'~{other.nick}'], f'{ch} members: {members}'

@test
def invite_with_space_in_channel_name_rejected():
    # 'INVITE nick :#chan 1' reached b.test as an invitation to #chan, which
    # let the target into it although it was invite-only
    op = client('vo', B, caps=[])
    t = client('vt', B, caps=[])
    i = client('vi', A, caps=[])
    ch = f'#vi{next(_n)}'
    join(ch, op)
    op.send(f'MODE {ch} +i')
    op.wait(' MODE ')
    i.send(f'INVITE {t.nick} :{ch} 1')
    li, lt = drain(i, t)
    assert not find(lt, lambda l: cmd_of(l) == 'INVITE'), f'invited: {lt}'
    assert find(li, lambda l: cmd_of(l) == '403' and f' {ch} 1 :' in l), \
        f'no ERR_NOSUCHCHANNEL: {li}'
    t.send(f'JOIN {ch}')
    lt = drain(t)[0]
    assert not find(lt, lambda l: cmd_of(l) == 'JOIN'), \
        f'{t.nick} joined invite-only {ch}: {lt}'

@test
def bad_channel_names_from_jelp_ignored():
    # names from servers get the same character check (but not the local
    # limits). a message with a bad one is ignored with a warning, and the
    # link stays up. FJOIN and INVITE for a user on b.test aren't passed on.
    a = client('jn', A, caps=[])
    b = client('jo', B, caps=[])
    n = next(_n)
    f = Fake()
    try:
        uid, buid = f.uid(a.nick), f.uid(b.nick)
        now = int(time.time())
        f.send(f':9 BURST {now}',
               f':9 UID 9ba {now} + {nick("jbad")} u fake.host fake.host '
               '127.0.0.9 :Fake',
               f':9 ENDBURST {now}')
        long_name = f'#jl{n}' + 'x' * 60    # over our length limit
        pos = log_size()
        f.send(f':9 SJOIN #js{n}\x07x {now} + :9ba',
               f':9 SJOIN #js{n},x {now} + :9ba',
               f':9ba JOIN #jj{n}\x07x {now}',
               f':9 FJOIN {uid} :#jf{n} 1',
               f':9 FJOIN {buid} #jf{n}\x07x',
               f':9ba INVITE {uid} :#ji{n} 1',
               f':9ba INVITE {buid} :#ji{n} 1',
               f':9 SJOIN {long_name} {now} +nt :9ba',
               f':9 SJOIN #jg{n} {now} +nt :9ba')   # a good one
        la, lb = drain(a, b)
        for c in (a, b):
            lines = list_lines(c)
            made = find(lines, lambda l: any(f'#j{k}{n}' in l for k in 'sjfi'))
            assert not made, f'created for {c.nick}: {made}'
            assert find(lines, lambda l: f' {long_name} ' in l), \
                f'{c.nick}: a name over our length limit was refused'
            assert find(lines, lambda l: f' #jg{n} ' in l), \
                f'{c.nick}: the good SJOIN after the bad ones was lost'
        for c, lc in ((a, la), (b, lb)):
            assert not find(lc, lambda l: cmd_of(l) in ('JOIN', 'INVITE')), \
                f'{c.nick} was joined or invited: {lc}'
        f.read(0.5)
        assert '<closed>' not in f.log, 'link dropped'
        log = log_since(pos)
        for cmd, want in (('SJOIN', 2), ('JOIN', 1), ('FJOIN', 2), ('INVITE', 2)):
            got = log.count(f'fake.test (9) sent {cmd} with invalid channel name')
            assert got == want, f'{got} warnings for {cmd}: {log[-1500:]}'
    finally:
        f.close()

@test
def bad_channel_names_from_ts6_ignored():
    # the same over TS6, where JOIN can have the name last
    a = client('tn', A, caps=[])
    b = client('tp', B, caps=[])
    n = next(_n)
    f = Fake6()
    try:
        assert f.ready, f'TS6 link failed: {f.log}'
        now = int(time.time())
        f.send(f':9ZZ EUID {nick("tbad")} 1 {now} +i u fake.host 127.0.0.9 '
               '9ZZBCN001 * * :Bad')
        pos = log_size()
        f.send(f':9ZZ SJOIN {now} #ts{n}\x07x + :@9ZZBCN001',
               f':9ZZ SJOIN {now} #ts{n},x + :9ZZBCN001',
               f':9ZZBCN001 JOIN {now} :#tj{n} 1',
               f':9ZZ SJOIN {now} #tg{n} +nt :9ZZBCN001')   # a good one
        drain(a)
        for c in (a, b):
            lines = list_lines(c)
            made = find(lines, lambda l: f'#ts{n}' in l or f'#tj{n}' in l)
            assert not made, f'created for {c.nick}: {made}'
            assert find(lines, lambda l: f' #tg{n} ' in l), \
                f'{c.nick}: the good SJOIN after the bad ones was lost'
        f.read(0.5)
        assert '<closed>' not in f.log, 'link dropped'
        log = log_since(pos)
        for cmd, want in (('SJOIN', 2), ('JOIN', 1)):
            got = len(re.findall(r'fake6\.test \(\d+\) sent '
                                 f'{cmd} with invalid channel name', log))
            assert got == want, f'{got} warnings for {cmd}: {log[-1500:]}'
    finally:
        f.close()
