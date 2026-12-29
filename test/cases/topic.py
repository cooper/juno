# Topics.
from lib.harness import *

@test
def topics_are_bursted():
    a = client('tb', A, caps=[])
    ch = f'#tb{next(_n)}'
    join(ch, a)
    a.send(f'TOPIC {ch} :burst me')
    drain(a)
    f = Fake()
    try:
        f.read(2)
        assert find(f.log, lambda l: cmd_of(l) == 'TOPICBURST' and ch in l
                    and l.endswith(':burst me')), \
            f'no TOPICBURST: {[l for l in f.log if ch in l]}'
    finally:
        f.close()

# TOPIC #channel : clears the topic, here and on the other server
@test
def topic_can_be_cleared():
    a = client('tc', A, caps=[])
    b = client('tc', B, caps=[])
    ch = f'#tc{next(_n)}'
    join(ch, a, b)
    a.send(f'TOPIC {ch} :soon gone')
    for c in (a, b):
        c.wait(f' TOPIC {ch} :soon gone')
    a.send(f'TOPIC {ch} :')
    for c in (a, b):
        l = c.wait(f' TOPIC {ch} ')
        assert params_of(l)[-1] == '', f'{c.nick}: not cleared: {l}'
    for c in (a, b):
        c.send(f'TOPIC {ch}')
        l = c.wait(f' {ch} ')
        assert cmd_of(l) == '331', f'{c.nick}: topic still set: {l}'
