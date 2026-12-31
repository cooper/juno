# draft/pre-away.
from lib.harness import *
from lib.common import *

PRE_AWAY = 'draft/pre-away'

NOT_PRESENT = 'Not present'     # what clients without the cap see for AWAY *

# the reason in the RPL_AWAY that c gets from WHOIS nick, or None
def whois_away(c, nick):
    pos = len(c.log)
    c.send(f'WHOIS {nick}')
    c.wait(' 318 ')
    away = find(c.log[pos:], lambda l: cmd_of(l) == '301')
    return params_of(away[0])[2] if away else None

# the lines c got before RPL_WELCOME
def before_welcome(c):
    return c.log[:next(i for i, l in enumerate(c.log) if cmd_of(l) == '001')]

@test
def pre_away_before_cap_end():
    assert PRE_AWAY in CAPS, f'{PRE_AWAY} not offered: {CAPS}'
    o = client('po', A, caps=[])
    r = client('pr', B, caps=[])

    # with the cap, AWAY is accepted before registration and the user
    # starts out away, on b.test too
    t = client('pa', A, caps=[PRE_AWAY], pre=['AWAY :out to lunch'])
    assert t.acked == [PRE_AWAY], f'cap not acked: {t.log}'
    pre = before_welcome(t)
    assert find(pre, lambda l: cmd_of(l) == '306'), f'no RPL_NOWAWAY: {pre}'
    time.sleep(0.5)
    assert whois_away(o, t.nick) == 'out to lunch', f'not away: {o.log[-8:]}'
    assert whois_away(r, t.nick) == 'out to lunch', f'not away on b.test: {r.log[-8:]}'

    # AWAY with no reason before registration takes it back
    t = client('pa', A, caps=[PRE_AWAY], pre=['AWAY :brb', 'AWAY'])
    pre = before_welcome(t)
    assert find(pre, lambda l: cmd_of(l) == '305'), f'no RPL_UNAWAY: {pre}'
    assert whois_away(o, t.nick) is None, f'still away: {o.log[-8:]}'

    # without it, AWAY is still unknown until registration
    u = client('pn', A, caps=[], pre=['AWAY :too early'])
    pre = before_welcome(u)
    assert find(pre, lambda l: cmd_of(l) == '421' and params_of(l)[1] == 'AWAY'), \
        f'no ERR_UNKNOWNCOMMAND: {pre}'
    assert not find(u.log, lambda l: cmd_of(l) == '306'), f'set away: {u.log}'
    assert whois_away(o, u.nick) is None, f'away without the cap: {o.log[-8:]}'

@test
def pre_away_star():
    t = client('ps', A, caps=[PRE_AWAY], pre=['AWAY *'])
    x = client('px', A, caps=[PRE_AWAY, 'away-notify'])     # sees *
    y = client('py', A, caps=['away-notify'])               # sees NOT_PRESENT
    z = client('pz', B, caps=['away-notify'])               # same, on b.test
    want = {x: '*', y: NOT_PRESENT, z: NOT_PRESENT}
    time.sleep(0.5)

    # RPL_AWAY in WHOIS and for a PRIVMSG
    for c, w in want.items():
        got = whois_away(c, t.nick)
        assert got == w, f'{c.nick} WHOIS: {got!r}, wanted {w!r}'
    y.send(f'PRIVMSG {t.nick} :hello?')
    away = find(y.read(0.8), lambda l: cmd_of(l) == '301')
    assert away and params_of(away[0])[2] == NOT_PRESENT, f'PRIVMSG: {y.log[-5:]}'

    # away-notify on joining a channel while away, then for AWAY * sent
    # after registration
    chan = f'#pre{next(_n)}'
    join(chan, x, y, z)
    for step in (f'JOIN {chan}', 'AWAY *'):
        t.send(step)
        for c, lines in zip(want, drain(*want, t=1.2)):
            away = from_nick(lines, t.nick, 'AWAY')
            assert len(away) == 1 and params_of(away[0]) == [want[c]], \
                f'{step}: {c.nick} got {lines}'
        if step.startswith('JOIN'):
            t.send('AWAY')
            drain(t, *want)

@test
def pre_away_monitor_online():
    tn = nick('pm')
    w1 = client('pw', A, caps=[])
    w2 = client('pw', B, caps=[])
    for w in (w1, w2):
        w.send(f'MONITOR + {tn}')
    drain(w1, w2)
    C(tn, A, caps=[PRE_AWAY], pre=['AWAY :not here yet'])
    for l in drain(w1, w2, t=1.2):
        assert find(l, lambda x: cmd_of(x) == '730' and tn in x), \
            f'no 730 for a user away from the start: {l}'
