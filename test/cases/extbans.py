# Extended bans.
from lib.harness import *
from lib.common import *

@test
def account_extban_isupport():
    c = client('ae', caps=[])
    c.send('VERSION')
    toks = {}
    for l in find(c.read(1), lambda l: ' 005 ' in l):
        for t in strip_tags(l).split(' :')[0].split()[3:]:
            k, _, v = t.partition('=')
            toks[k] = v
    assert toks.get('EXTBAN') == '$,or', f'EXTBAN: {toks.get("EXTBAN")}'
    assert toks.get('ACCOUNTEXTBAN') == 'r', \
        f'ACCOUNTEXTBAN: {toks.get("ACCOUNTEXTBAN")}'

@test
def account_extban_matches_accounts():
    op = client('ao', A)
    bad = client('ab', A)
    good = client('ag', A)
    anon = client('an', A)
    f = Fake()
    try:
        f.send(f':9 SASLSET a.test {f.uid(bad.nick)} * * * Bad[Acct]',
               f':9 SASLSET a.test {f.uid(good.nick)} * * * goodacct')
        drain(bad, good)

        # $r:account follows rfc1459 casemapping and takes wildcards
        for mask in ('$r:bad{acct}', '$r:BAD*'):
            ch = f'#ae{next(_n)}'
            join(ch, op)
            op.send(f'MODE {ch} +b {mask}')
            op.wait(f'MODE {ch} +b {mask}')
            assert not can_join(bad, ch), f'{mask} did not ban Bad[Acct]'
            assert can_join(good, ch), f'{mask} banned goodacct'
            assert can_join(anon, ch), f'{mask} banned a logged-out user'

        # $r alone matches anyone logged in
        ch = f'#ae{next(_n)}'
        join(ch, op)
        op.send(f'MODE {ch} +b $r')
        op.wait(f'MODE {ch} +b $r')
        assert not can_join(good, ch), '$r did not ban goodacct'
        assert can_join(anon, ch), '$r banned a logged-out user'
    finally:
        f.close()
