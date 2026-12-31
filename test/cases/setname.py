# setname, and forced changes of a user's details.
from lib.harness import *

@test
def setname_flow():
    a = client('na', A, caps=ALL)
    b = client('nb', A, caps=['setname'])
    x = client('nx', A, caps=[])
    c = client('nc', B, caps=['setname'])
    ch = f'#sn{next(_n)}'
    join(ch, a, b, x, c)
    a.send('SETNAME :Brand New Name')
    la, lb, lx, lc = drain(a, b, x, c, t=1.5)
    assert find(la, lambda l: 'SETNAME' in l and 'Brand New Name' in l), f'no SETNAME to self: {la}'
    assert find(lb, lambda l: 'SETNAME' in l), f'local cap member: {lb}'
    assert not find(lx, lambda l: 'SETNAME' in l), f'non-cap member got SETNAME: {lx}'
    assert find(lc, lambda l: 'SETNAME' in l and a.nick in l), f'remote cap member: {lc}'
    c.send(f'WHOIS {a.nick}')
    w = c.read(1)
    assert find(w, lambda l: ' 311 ' in l and 'Brand New Name' in l), f'remote WHOIS realname: {w}'

@test
def setname_too_long_fails():
    a = client('nl', A, caps=ALL)
    a.send('SETNAME :' + 'x' * 600)
    la = a.read(1)
    assert find(la, lambda l: 'FAIL SETNAME INVALID_REALNAME' in l), la

@test
def forced_user_info_relayed():
    b = client('fu', B, caps=[])
    f = Fake()
    try:
        now = int(time.time())
        f.send(f':9 BURST {now}',
               f':9 UID 9ad {now} + fakehost u old.host old.host 127.0.0.9 :Fake',
               f':9 ENDBURST {now}',
               '@host=new.host :9 FUSERINFO 9ad')
        time.sleep(1)
        b.send('WHOIS fakehost')
        w = b.read(1.5)
        assert find(w, lambda l: ' 311 ' in l and 'new.host' in l), \
            f'FUSERINFO not relayed to b.test: {w}'
    finally:
        f.close()

@test
def setname_relayed_to_ts6():
    # a realname change relayed over JELP reaches TS6 servers
    b = client('st', B, caps=[])
    f = Fake6()
    try:
        assert f.ready, f'TS6 link failed: {f.log}'
        b.send('SETNAME :Relayed Name')
        l = f.wait(lambda l: 'SETNAME' in l)
        assert l and 'ENCAP * SETNAME :Relayed Name' in l, \
            f'SETNAME not relayed to TS6: {f.log[-5:]}'
    finally:
        f.close()
