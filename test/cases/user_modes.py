# User mode changes and how they're relayed between servers.
from lib.harness import *

# the UMODE messages fake.test got for a user
def umodes_of(f, uid):
    return find(f.log, lambda l: cmd_of(l) == 'UMODE'
                and l.startswith(f':{uid} '))

@test
def umode_relayed_past_first_link():
    # a b.test user's mode change reaches fake.test, behind a.test
    b = client('uj', B, caps=[])
    f = Fake()
    try:
        uid = f.uid(b.nick)
        b.send(f'MODE {b.nick} +w')
        l = f.wait(lambda l: cmd_of(l) == 'UMODE' and l.startswith(f':{uid} '))
        assert l and params_of(l) == ['+w'], f'UMODE relayed as {l!r}'
    finally:
        f.close()

@test
def oper_mode_relayed_to_ts6_past_first_link():
    # services linked to a.test see that a b.test user is an oper
    b = client('uo', B, caps=[])
    f = Fake6()
    try:
        assert f.ready, f'TS6 link failed: {f.log}'
        uid = f.uid(b.nick)
        b.send('OPER admin test')
        b.wait(' 381 ')
        l = f.wait(lambda l: cmd_of(l) == 'MODE' and l.startswith(f':{uid} '))
        assert l and params_of(l) == [uid, '+o'], f'MODE relayed as {l!r}'
    finally:
        f.close()

@test
def umode_from_fake_server_reaches_b():
    # a fake.test user's mode change reaches b.test, two links away
    b = client('ub', B, caps=[])
    f = Fake()
    try:
        uid = f.uid(b.nick)
        n = nick('fakebot')
        now = int(time.time())
        f.send(f':9 BURST {now}',
               ':9 AUM bot:B',
               f':9 UID 9ub {now} + {n} u fake.host fake.host 127.0.0.9 :Fake',
               f':9 ENDBURST {now}',
               ':9ub UMODE +B',
               f':9ub PRIVMSG {uid} :after the mode')
        b.wait('after the mode')        # b.test has handled the UMODE
        b.send(f'WHOIS {n}')
        w = b.read(1.5)
        assert find(w, lambda l: ' 335 ' in l), f'+B not relayed to b.test: {w}'
    finally:
        f.close()

@test
def forced_umode_acknowledged_past_first_link():
    # fake.test forces a mode on a b.test user, and the UMODE b.test
    # acknowledges it with comes back through a.test
    b = client('ug', B, caps=[])
    f = Fake()
    try:
        uid = f.uid(b.nick)
        f.send(f':9 FUMODE {uid} +w')
        b.wait(f'MODE {b.nick} :+w')
        l = f.wait(lambda l: cmd_of(l) == 'UMODE' and l.startswith(f':{uid} '))
        assert l and params_of(l) == ['+w'], f'FUMODE acknowledged as {l!r}'
    finally:
        f.close()

@test
def umode_relayed_to_ts6_in_its_servers_letters():
    # a.test translates a fake.test user's modes for fake6.test from
    # fake.test's letters, not its own: o is deaf there, not IRC operator
    f6 = Fake6()
    try:
        assert f6.ready, f'TS6 link failed: {f6.log}'
        f = Fake()
        try:
            n = nick('umdeaf')
            now = int(time.time())
            f.send(f':9 BURST {now}',
                   ':9 AUM deaf:o',
                   f':9 UID 9ud {now} + {n} u fake.host fake.host 127.0.0.9 :Modes',
                   f':9 ENDBURST {now}')
            uid = f6.uid(n)
            f.send(':9ud UMODE +o')
            l = f6.wait(lambda l: cmd_of(l) == 'MODE' and l.startswith(f':{uid} '))
            assert l and params_of(l) == [uid, '+D'], f'MODE relayed as {l!r}'
        finally:
            f.close()
    finally:
        f6.close()

@test
def noop_umode_not_relayed():
    # fake.test gets the +w that follows a +i which changes nothing, and no
    # UMODE before it. b.test drops the +i itself, so this checks the end
    # result; noop_umode_from_fake_server_not_relayed checks a.test's guard
    b = client('un', B, caps=[])        # automodes +ix
    f = Fake()
    try:
        uid = f.uid(b.nick)
        b.send(f'MODE {b.nick} +i')
        b.send(f'MODE {b.nick} +w')
        f.wait(lambda l: l == f':{uid} UMODE +w')
        um = umodes_of(f, uid)
        assert um == [f':{uid} UMODE +w'], f'UMODEs for {b.nick}: {um}'
    finally:
        f.close()

@test
def noop_forced_umode_not_relayed():
    # an FUMODE which changes nothing isn't answered with an empty UMODE
    a = client('uf', A, caps=[])        # automodes +ix
    f = Fake()
    try:
        uid = f.uid(a.nick)
        f.send(f':9 FUMODE {uid} +i', f':9 FUMODE {uid} +w')
        f.wait(lambda l: l == f':{uid} UMODE +w')
        um = umodes_of(f, uid)
        assert um == [f':{uid} UMODE +w'], f'UMODEs for {a.nick}: {um}'
    finally:
        f.close()

@test
def noop_ts6_umode_not_relayed():
    # for a TS6 user, a.test relays what changed, not the mode string it got
    f6 = Fake6()
    try:
        assert f6.ready, f'TS6 link failed: {f6.log}'
        n = nick('umts')
        now = int(time.time())
        f6.send(f':9ZZ EUID {n} 1 {now} +i u fake.host 127.0.0.9 9ZZUMO001 * * :Modes')
        f = Fake()
        try:
            uid = f.uid(n)
            f6.send(':9ZZUMO001 MODE 9ZZUMO001 +i',
                    ':9ZZUMO001 MODE 9ZZUMO001 +w')
            f.wait(lambda l: l == f':{uid} UMODE +w')
            um = umodes_of(f, uid)
            assert um == [f':{uid} UMODE +w'], f'UMODEs for {n}: {um}'
        finally:
            f.close()
    finally:
        f6.close()

@test
def noop_umode_from_fake_server_not_relayed():
    # a UMODE from fake.test which changes nothing doesn't reach fake6.test
    # as MODE uid +
    f6 = Fake6()
    try:
        assert f6.ready, f'TS6 link failed: {f6.log}'
        f = Fake()
        try:
            n = nick('umjelp')
            now = int(time.time())
            f.send(f':9 BURST {now}',
                   ':9 AUM invisible:i wallops:w',
                   f':9 UID 9un {now} +i {n} u fake.host fake.host 127.0.0.9 :Modes',
                   f':9 ENDBURST {now}')
            uid = f6.uid(n)
            f.send(':9un UMODE +i', ':9un UMODE +w')
            f6.wait(lambda l: l == f':{uid} MODE {uid} +w')
            m = find(f6.log, lambda l: cmd_of(l) == 'MODE'
                     and l.startswith(f':{uid} '))
            assert m == [f':{uid} MODE {uid} +w'], f'MODEs for {n}: {m}'
        finally:
            f.close()
    finally:
        f6.close()
