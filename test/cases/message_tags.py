# message-tags: tags on messages, TAGMSG, msgid and server-time, and the size limits.
from lib.harness import *

def privmsg_scenario(cmdline_tags='+example=a\\sb;+draft/react=lol', text='hello world'):
    a = client('pa', A, caps=ALL)
    b = client('pb', A, caps=[])
    c = client('pc', B, caps=ALL)
    d = client('pd', B)
    ch = f'#t{next(_n)}'
    join(ch, a, b, c, d)
    a.send(f'@{cmdline_tags} PRIVMSG {ch} :{text}')
    la, lb, lc, ld = drain(a, b, c, d, t=1.5)
    return ch, (a, b, c, d), (la, lb, lc, ld)

@test
def channel_privmsg_tags_and_msgid():
    ch, _, (la, lb, lc, ld) = privmsg_scenario()
    pa = find(la, lambda l: 'PRIVMSG' in l)
    pb = find(lb, lambda l: 'PRIVMSG' in l)
    pc = find(lc, lambda l: 'PRIVMSG' in l)
    pd = find(ld, lambda l: 'PRIVMSG' in l)
    assert pa and pb and pc and pd, f'not delivered everywhere: {pa} {pb} {pc} {pd}'
    ta, tc = tags_of(pa[0]), tags_of(pc[0])
    assert 'msgid' in ta and 'msgid' in tc, f'msgid missing {pa} {pc}'
    assert ta['msgid'] == tc['msgid'], f'msgid differs: echo {ta["msgid"]} vs remote {tc["msgid"]}'
    assert ta.get('+example') == 'a\\sb' and tc.get('+example') == 'a\\sb', f'client tag not relayed: {pa} {pc}'
    assert tc.get('+draft/react') == 'lol', f'client tag not relayed remotely: {pc}'
    assert 'time' in ta and 'time' in tc, f'time missing: {pa} {pc}'
    assert re.match(r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$', ta['time']), ta['time']
    assert not pb[0].startswith('@') and not pd[0].startswith('@'), f'tags sent to non-tag clients: {pb} {pd}'

@test
def client_cannot_spoof_server_tags():
    a = client('sa', A, caps=ALL)
    c = client('sc', B, caps=ALL)
    e = client('se', A, caps=ALL)
    a.send(f'@msgid=SPOOF;account=admin;time=2000-01-01T00:00:00.000Z;batch=x;+ok=1 PRIVMSG {c.nick} :hi')
    a.send(f'@msgid=SPOOF;account=admin;time=2000-01-01T00:00:00.000Z;batch=x;+ok=1 PRIVMSG {e.nick} :hi')
    la, lc, le = drain(a, c, e, t=1.2)
    for who, ls in (('remote', lc), ('local', le), ('echo', la)):
        p = find(ls, lambda l: 'PRIVMSG' in l)
        assert p, f'{who} did not get message: {ls}'
        for l in p:
            t = tags_of(l)
            assert t.get('msgid') != 'SPOOF', f'{who}: spoofed msgid relayed: {l}'
            assert 'account' not in t, f'{who}: spoofed account relayed: {l}'
            assert not t.get('time', '').startswith('2000'), f'{who}: spoofed time: {l}'
            assert 'batch' not in t, f'{who}: spoofed batch: {l}'
            assert t.get('+ok') == '1', f'{who}: client tag lost: {l}'

@test
def tagmsg_channel_local_and_remote():
    a = client('ta', A, caps=ALL)
    b = client('tb', A, caps=[])
    c = client('tc', B, caps=ALL)
    d = client('td', B, caps=['echo-message'])
    ch = f'#tag{next(_n)}'
    join(ch, a, b, c, d)
    a.send(f'@+typing=active TAGMSG {ch}')
    la, lb, lc, ld = drain(a, b, c, d, t=1.5)
    assert find(la, lambda l: 'TAGMSG' in l), f'no TAGMSG echo: {la}'
    assert not find(lb, lambda l: 'TAGMSG' in l), f'TAGMSG to non-tags client: {lb}'
    pc = find(lc, lambda l: 'TAGMSG' in l)
    assert pc, f'remote member did not get TAGMSG: {lc}'
    assert tags_of(pc[0]).get('+typing') == 'active', pc
    assert not find(ld, lambda l: 'TAGMSG' in l), f'TAGMSG to remote non-tags client: {ld}'

@test
def tagmsg_remote_user():
    a = client('tu', A, caps=ALL)
    c = client('tv', B, caps=ALL)
    a.send(f'@+typing=active TAGMSG {c.nick}')
    la, lc = drain(a, c, t=1.2)
    pc = find(lc, lambda l: 'TAGMSG' in l)
    assert pc and tags_of(pc[0]).get('+typing') == 'active', f'remote TAGMSG: {lc}'
    assert find(la, lambda l: 'TAGMSG' in l), f'no echo: {la}'

# client-only tag names outside the grammar, '+' [ vendor '/' ] key_name, are
# dropped; the rest of the message is still relayed
@test
def tagmsg_invalid_client_tag_names_dropped():
    a = client('ia', A, caps=ALL)
    e = client('ie', A, caps=ALL)
    c = client('ic', B, caps=ALL)
    ch = f'#inv{next(_n)}'
    join(ch, a, e, c)
    bad = ['+bad!name', '+under_score', '+a/b/c', '+/novendor', '+novalue/',
           '+comé', '+x,y']
    a.send('@' + ';'.join(f'{k}=1' for k in bad) +
           f';+typing=active;+example.com/ok-1=2 TAGMSG {ch}')
    for who, ls in zip(('echo', 'local', 'remote'), drain(a, e, c, t=1.5)):
        p = find(ls, lambda l: cmd_of(l) == 'TAGMSG')
        assert p, f'{who} did not get the TAGMSG: {ls}'
        t = tags_of(p[0])
        assert not [k for k in t if k in bad], f'{who}: invalid tag relayed: {p[0]}'
        assert t.get('+typing') == 'active' and t.get('+example.com/ok-1') == '2', \
            f'{who}: valid tag lost: {p[0]}'

    # with nothing valid left, the TAGMSG would be empty, so it isn't sent
    a.send(f'@+bad!name=1;+under_score TAGMSG {ch}')
    a.send(f'@+a/b/c TAGMSG {c.nick}')
    for who, ls in zip(('echo', 'local', 'remote'), drain(a, e, c, t=1.5)):
        assert not find(ls, lambda l: cmd_of(l) == 'TAGMSG'), \
            f'{who}: TAGMSG with only invalid tags sent: {ls}'

@test
def numerics_have_no_msgid():
    a = client('nm', A, caps=ALL)
    a.send('WHOIS ' + a.nick)
    la = a.read(1)
    n = find(la, lambda l: ' 311 ' in l)
    assert n, la
    assert 'msgid' not in tags_of(n[0]), f'msgid on numeric: {n[0]}'

@test
def no_tags_without_caps():
    d = client('nt', A)  # no CAP at all
    d.send('WHOIS ' + d.nick)
    ld = d.read(1)
    assert ld and not any(l.startswith('@') for l in ld), ld

@test
def time_tag_on_other_messages():
    a = client('ti', A, caps=['server-time'])
    b = client('tj', A, caps=[])
    ch = f'#ti{next(_n)}'
    join(ch, a)
    b.send(f'JOIN {ch}')
    la = drain(a)[0]
    j = find(la, lambda l: 'JOIN' in l)
    assert j and 'time' in tags_of(j[0]), f'no time on JOIN for server-time client: {la}'

@test
def message_tags_parsing_escapes():
    a = client('pe', A, caps=ALL)
    b = client('pf', A, caps=ALL)
    a.send(f'@+v=a\\:b\\sc\\\\d\\r\\n;+empty=;+bare PRIVMSG {b.nick} :x')
    lb = drain(b)[0]
    p = find(lb, lambda l: 'PRIVMSG' in l)
    assert p, lb
    t = tags_of(p[0])
    assert t.get('+v') == 'a\\:b\\sc\\\\d\\r\\n', f'escape roundtrip: {p[0]}'
    assert '+bare' in t, p[0]
    assert ';;' not in p[0].split(' ')[0] and not p[0].split(' ')[0].endswith(';'), p[0]

@test
def tagmsg_without_message_tags_cap():
    a = client('tw', A, caps=['echo-message'])
    b = client('tx', A, caps=ALL)
    a.send(f'@+typing=active TAGMSG {b.nick}')
    lb = drain(b)[0]
    assert not find(lb, lambda l: 'TAGMSG' in l), f'TAGMSG from non-message-tags client relayed: {lb}'

@test
def tags_up_to_4094_bytes_accepted():
    a = client('tl', A, caps=ALL)
    b = client('tm', A, caps=ALL)
    # tag data = '+a=' + 4091 bytes = 4094, longer than the 2048 line limit
    a.send(f'@+a={"x" * 4091} PRIVMSG {b.nick} :hi')
    lb = drain(b)[0]
    p = find(lb, lambda l: cmd_of(l) == 'PRIVMSG')
    assert p, f'legal tag data not delivered: {[l[:80] for l in lb]}'
    assert tags_of(p[0]).get('+a') == 'x' * 4091, 'client tag altered'
    assert alive(a), 'sender was disconnected'

@test
def tags_over_4094_bytes_rejected_with_417():
    a = client('tn', A, caps=ALL)
    b = client('to', A, caps=ALL)
    a.send(f'@+a={"x" * 4092} PRIVMSG {b.nick} :hi')
    la, lb = drain(a, b)
    assert find(la, lambda l: ' 417 ' in l), f'no 417: {[l[:80] for l in la]}'
    assert not find(lb, lambda l: cmd_of(l) == 'PRIVMSG'), 'over-limit message delivered'
    assert alive(a), 'sender was disconnected instead of getting 417'

@test
def tags_unbounded_line_still_disconnects():
    s = raw()
    s.sendall(b'NICK huge' + str(next(_n)).encode() + b'\r\nUSER u 0 * :r\r\n')
    raw_read(s, 1.0)
    try:
        for _ in range(20):                 # no newline ever
            s.sendall(b'@+a=' + b'x' * 1000)
    except (ConnectionResetError, BrokenPipeError):
        pass
    lines = raw_read(s, 1.5)
    assert find(lines, lambda l: l.startswith('ERROR') or l == '<closed>'), \
        f'no disconnect: {lines[-3:]}'

@test
def message_part_still_limited():
    a = client('tp', A, caps=ALL)
    a.send(f'@+a=b PRIVMSG x :{"y" * 3000}')
    la = a.read(1.5)
    assert find(la, lambda l: cmd_of(l) == 'ERROR'), f'long message part not limited: {la}'

@test
def tag_section_ends_like_the_parser():
    # NUL and CR are dropped, and a tab ends the tags like a space does, so
    # neither can make room for a longer message part
    for line in (b'@' + b'\0' * 3000 + b' PRIVMSG x :' + b'y' * 3000,
                 b'@+a=b\tPRIVMSG\tx\t:' + b'y' * 3000):
        a = client('tr', A, caps=ALL)
        a.send(line)
        la = a.read(1.5)
        assert find(la, lambda l: cmd_of(l) == 'ERROR'), \
            f'long message part not limited: {line[:12]}: {la}'
