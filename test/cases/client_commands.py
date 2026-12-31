# Replies to ordinary client commands.
from lib.harness import *
from lib.common import *

@test
def info_and_lusers_numerics():
    c = client('in', A, caps=[])
    c.send('INFO')
    lines = c.read(1.5)
    info = find(lines, lambda l: cmd_of(l) in ('371', '372'))
    assert info and all(cmd_of(l) == '371' for l in info), \
        f'INFO lines should be RPL_INFO (371), not RPL_MOTD (372): {info[:3]}'
    end = find(lines, lambda l: cmd_of(l) == '374')
    assert end and params_of(end[0])[1:] == ['End of INFO list'], end
    c.send('LUSERS')
    me = find(c.read(1), lambda l: cmd_of(l) == '255')
    assert me and len(params_of(me[0])) == 2 \
        and params_of(me[0])[1].startswith('I have '), me

@test
def lines_without_a_command_ignored():
    pos = log_size()
    a = client('nc', A, caps=ALL)
    a.send('@a=b')
    a.send(':x')
    assert alive(a)
    log = log_since(pos)
    assert 'uninitialized' not in log, log[-500:]

@test
def kick_user_not_in_channel_441_order():
    # ERR_USERNOTINCHANNEL is <nick> <channel>, as it is for MODE +o
    op = client('ko', A, caps=[])
    t = client('kt', A, caps=[])
    ch = f'#ko{next(_n)}'
    join(ch, op)
    op.send(f'KICK {ch} {t.nick} :bye')
    l = find(drain(op)[0], lambda l: cmd_of(l) == '441')
    assert l and params_of(l[0])[:3] == [op.nick, t.nick, ch], \
        f'bad ERR_USERNOTINCHANNEL: {l}'

@test
def ison_space_separated_trailing():
    a = client('ia')
    b = client('ib', B)
    drain(a, b)
    missing = nick('nobody')

    # nicks as separate parameters, and space-separated in the trailing one
    for line in (f'ISON {a.nick} {b.nick} {missing}',
                 f'ISON :{a.nick} {b.nick} {missing}',
                 f'ISON {a.nick} :{b.nick}  {missing}'):
        a.send(line)
        l = wait_for(a, lambda l: cmd_of(l) == '303')
        assert l, f'no 303 for {line}'
        assert sorted(params_of(l)[-1].split()) == sorted([a.nick, b.nick]), l

# RFC 2812 3.6.8: each reply is <nick>['*']'='<'+'|'-'><user>@<host>,
# with no nick! before the user@host
@test
def userhost_reply_format():
    c, t = client('uh'), client('ut')
    t.send('AWAY :gone')
    t.wait(' 306 ')
    c.send(f'WHOIS {t.nick}')
    w = params_of(c.wait(' 311 '))
    c.send(f'USERHOST {c.nick} {t.nick} nobody{next(_n)}')
    l = c.wait(' 302 ')
    got = params_of(l)[-1].split()
    assert got == [f'{c.nick}=+{w[2]}@{w[3]}', f'{t.nick}=-{w[2]}@{w[3]}'], l
