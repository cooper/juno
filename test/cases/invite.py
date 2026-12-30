# INVITE and invite-notify.
from lib.harness import *

@test
def invite_nonexistent_channel():
    pos = log_size()
    i = client('ia', A, caps=[])
    t = client('ib', A, caps=[])
    ch = '#nochan' + str(next(_n))
    i.send(f'INVITE {t.nick} {ch}')
    li, lt = drain(i, t)
    assert find(li, lambda l: ' 341 ' in l), f'no RPL_INVITING: {li}'
    assert find(lt, lambda l: cmd_of(l) == 'INVITE' and ch in l), f'target got no INVITE: {lt}'
    assert 'exception' not in log_since(pos).lower(), 'exception logged'

@test
def invite_notify_local_members_no_remote_errors():
    pos = log_size()
    i = client('ic', A, caps=[])
    m = client('id', A, caps=['invite-notify'])
    r = client('ie', B, caps=['invite-notify'])
    t = client('if', A, caps=[])
    ch = '#inv' + str(next(_n))
    join(ch, i, m, r)
    i.send(f'INVITE {t.nick} {ch}')
    li, lm, lt = drain(i, m, t)
    assert find(lt, lambda l: cmd_of(l) == 'INVITE'), lt
    assert find(lm, lambda l: cmd_of(l) == 'INVITE' and t.nick in l), f'no invite-notify: {lm}'
    log = log_since(pos)
    assert 'nonlocal' not in log and 'exception' not in log.lower(), log[-500:]
