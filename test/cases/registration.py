# Connection registration.
from lib.harness import *

@test
def host_hiding_without_warning():
    pos = log_size()
    a = client('hx', A, caps=[])        # +x on connect
    a.send(f'MODE {a.nick} -x')
    a.read(1)
    a.send(f'MODE {a.nick} +x')
    la = a.read(1)
    assert find(la, lambda l: ' 396 ' in l), f'no RPL_HOSTHIDDEN: {la}'
    log = log_since(pos)
    assert 'Redundant argument' not in log, log[-500:]

@test
def no_self_notifications_before_welcome():
    # the host is cloaked during registration (automodes +x). the client is
    # told with RPL_HOSTHIDDEN after the welcome, not with CHGHOST before it.
    a = client('hw', A, caps=['chghost', 'account-notify'])
    welcome = next(i for i, l in enumerate(a.log) if ' 001 ' in l)
    early = [l for l in a.log[:welcome] if cmd_of(l) in ('CHGHOST', 'ACCOUNT')]
    assert not early, f'sent before the welcome: {early}'
    assert find(a.log[welcome:], lambda l: ' 396 ' in l), \
        f'no RPL_HOSTHIDDEN after the welcome: {a.log}'
