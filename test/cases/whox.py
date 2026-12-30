# WHOX.
from lib.harness import *

# the RPL_WHOSPCRPL (354) params after the requesting nick, keyed by the
# param at nick_at
def whox(c, query, nick_at):
    start = len(c.log)
    c.send(f'WHO {query}')
    c.wait(' 315 ')
    return {p[nick_at]: p for p in
            (params_of(l)[1:] for l in c.log[start:] if cmd_of(l) == '354')}

@test
def whox_account_idle_and_op_level():
    # %tnuhaflor gives: type, user, host, nick, flags, idle, account, op level,
    # realname. a logged-out user's account is 0, not *, and op level is n/a.
    q = client('wq', A)
    i = client('wi', A)
    o = client('wo', A)
    ch = f'#wx{next(_n)}'
    join(ch, q, i, o)
    f = Fake()
    try:
        f.send(f':9 SASLSET a.test {f.uid(i.nick)} * * * wxacct')
        drain(i)
        rows = whox(q, f'{ch} %tnuhaflor,42', 3)
        assert set(rows) == {q.nick, i.nick, o.nick}, rows
        for n, p in rows.items():
            assert p[0] == '42' and p[7] == 'n/a' and p[8] == 'Real Name', p
            assert 0 <= int(p[5]) < 600, f'{n}: idle {p[5]}'
        assert rows[i.nick][6] == 'wxacct', rows[i.nick]
        assert rows[o.nick][6] == '0', f'logged-out account: {rows[o.nick]}'
    finally:
        f.close()

@test
def whox_remote_user_idle_is_zero():
    # a.test can't see how long a b.test user has been idle
    q = client('wr', A)
    b = client('wb', B)
    join(f'#wr{next(_n)}', q, b)       # they're +i
    rows = whox(q, f'{b.nick} %tnla,7', 1)
    assert b.nick in rows, rows
    assert rows[b.nick] == ['7', b.nick, '0', '0'], rows[b.nick]
