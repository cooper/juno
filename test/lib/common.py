# Helpers that more than one file in test/cases/ uses.
from lib.harness import *

CAPS = ls_caps()

EI = 'draft/extended-isupport'

# start SASL on an unregistered raw connection, returning what it got
def sasl_start(s, mech):
    s.sendall(b'CAP LS 302\r\nNICK sx%d\r\nUSER u 0 * :r\r\nCAP REQ :sasl\r\n'
              % next(_n))
    raw_read(s, 0.8)
    s.sendall(f'AUTHENTICATE {mech}\r\n'.encode())
    return raw_read(s, 1)

def services6():
    f = Fake6(name='services6.test', sid='9SV')
    assert f.ready, f'TS6 link as services failed: {f.log}'
    return f

# a.test's ircd.conf, beside its log
A_CONF = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(LOG))),
                      'etc', 'ircd.conf') if LOG else ''

def a_conf():
    with open(A_CONF) as f:
        return f.read()

# the RPL_LIST lines a client gets
def list_lines(c):
    pos = len(c.log)
    c.send('LIST')
    c.wait(' 323 ')
    return [l for l in c.log[pos:] if cmd_of(l) == '322']

# true if a client sees a channel with exactly this name in LIST
def listed(c, name):
    line = re.compile(re.escape(f' 322 {c.nick} {name} ') + r'\d+ :')
    return any(line.search(l) for l in list_lines(c))

# a channel's modes, TS and members, as a member sees them
def chan_state(c, ch):
    pos = len(c.log)
    c.send(f'MODE {ch}')
    c.send(f'NAMES {ch}')
    c.wait(' 366 ')
    lines = c.log[pos:]
    num = lambda n: [params_of(l)[1:] for l in lines if cmd_of(l) == n]
    return (num('324'), num('329'),
            sorted(m for p in num('353') for m in p[-1].split()))

# the first line c reads within t seconds that pred accepts, or None
def wait_for(c, pred, t=5):
    end = time.time() + t
    while time.time() < end:
        for l in c.read(0.3):
            if pred(l):
                return l
    return None

# a client opered with the admin block, which has all flags
def oper(base, port=A):
    c = client(base, port, caps=[])
    c.send('OPER admin test')
    c.wait('You are now subscribed to')
    return c

# whether c sees n as an IRC operator in WHOIS
def whois_oper(c, n):
    mark = len(c.log)
    c.send(f'WHOIS {n}')
    c.wait(' 318 ')
    return bool(find(c.log[mark:], lambda l: cmd_of(l) == '313'
                     and params_of(l)[1] == n))

# a line telling c that its user modes changed by mode, e.g. '+o'
def umode(c, mode):
    return lambda l: cmd_of(l) == 'MODE' and params_of(l) == [c.nick, mode]

# whether c can join ch. a user who can is parted again.
def can_join(c, ch):
    c.send(f'JOIN {ch}')
    end = time.time() + 5
    while time.time() < end:
        for l in c.read(0.3):
            if cmd_of(l) == 'JOIN' and l.startswith(f':{c.nick}!'):
                c.send(f'PART {ch}')
                c.wait(' PART ')
                return True
            if cmd_of(l) == '474':
                return False
    raise Exception(f'{c.nick}: no JOIN or 474 for {ch}; '
                    f'log tail: {c.log[-10:]}')

# lines from nick with one of the given commands
def from_nick(lines, nick, *cmds):
    return find(lines, lambda l: cmd_of(l) in cmds and
                strip_tags(l).startswith(f':{nick}!'))

__all__ = [n for n in dir() if not n.startswith('__')]
