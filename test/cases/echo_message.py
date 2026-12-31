# echo-message.
from lib.harness import *

@test
def echo_privmsg_to_remote_user():
    a = client('ea', A, caps=ALL)
    c = client('ec', B, caps=ALL)
    a.send(f'PRIVMSG {c.nick} :yo')
    la, lc = drain(a, c, t=1.2)
    pa = find(la, lambda l: 'PRIVMSG' in l)
    pc = find(lc, lambda l: 'PRIVMSG' in l)
    assert pc, 'remote user did not receive'
    assert pa, f'no echo for message to remote user: {la}'
    assert tags_of(pa[0]).get('msgid') == tags_of(pc[0]).get('msgid'), f'{pa} vs {pc}'

@test
def echo_command_single_copy_same_msgid():
    a = client('ea', A, caps=ALL)
    b = client('eb', A, caps=ALL)
    c = client('ec', A, caps=['message-tags'])     # no echo-message
    ch = '#echo' + str(next(_n))
    join(ch, a, b, c)
    a.send(f'ECHO {ch} :hello')
    la, lb = drain(a, b)
    ea = find(la, lambda l: cmd_of(l) == 'PRIVMSG')
    eb = find(lb, lambda l: cmd_of(l) == 'PRIVMSG')
    assert len(ea) == 1, f'echo-message client should get one copy: {ea}'
    assert eb and tags_of(ea[0]).get('msgid') == tags_of(eb[0]).get('msgid'), (ea, eb)
    c.send(f'ECHO {ch} :again')
    lc = find(drain(c)[0], lambda l: cmd_of(l) == 'PRIVMSG' and 'again' in l)
    assert len(lc) == 1, f'ECHO without echo-message: {lc}'
