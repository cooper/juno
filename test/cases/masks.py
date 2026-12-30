# Wildcard mask matching.
from lib.harness import *
from lib.common import *

@test
def mask_wildcards_match_quickly():
    # a mask with many wildcards used to be matched by a backtracking regex,
    # which froze the server for minutes on a subject like this one.
    op = client('mw', A)
    watcher = client('mx', A)
    ch = f'#mw{next(_n)}'
    join(ch, op)
    mask = '*a' * 9 + '*b*!*@*'
    op.send(f'MODE {ch} +b {mask}')
    op.wait(f'MODE {ch} +b ')
    name = 'b' + 'a' * 28
    victim = C(name, A, user=name)
    started = time.time()
    assert can_join(victim, ch), 'the mask does not match this user'
    assert alive(watcher), 'the server stopped answering while matching'
    took = time.time() - started
    assert took < 4, f'matching took {took:.1f}s'

@test
def mask_wildcards_semantics():
    op = client('ms', A)
    ch = f'#ms{next(_n)}'
    join(ch, op)
    joe = C('wild-joe', A, user='joe')
    for mask, banned in (
        ('wild-joe!*@*',        True),      # literal
        ('WILD-JOE!*@*',        True),      # case-insensitive
        ('wild-j?e!*@*',        True),      # ? is exactly one character
        ('wild-jo?e!*@*',       False),
        ('w*d-*e!*j*e@*',       True),      # several *
        ('*!*joe@*',            True),      # * may match nothing
        ('**wild***joe**!*@*',  True),      # runs of * are one *
        ('wild-joe',            False),     # the whole mask must match
        ('*!*@*.nowhere',       False),
    ):
        op.send(f'MODE {ch} +b {mask}')
        op.wait(f'MODE {ch} +b ')
        got = not can_join(joe, ch)
        op.send(f'MODE {ch} -b {mask}')
        op.wait(f'MODE {ch} -b ')
        assert got == banned, f'{mask}: banned={got}, expected {banned}'

@test
def mask_matches_casemapped_characters():
    # under rfc1459 casemapping [ ] \ ~ are the uppercase of { } | ^, in the
    # mask and in what it is matched against alike.
    op = client('mb', A)
    ch = f'#mb{next(_n)}'
    join(ch, op)
    joe = C('[away]jo^e', A, user='joe')
    for mask in ('[away]jo^e!*@*', '{AWAY}jo~e!*@*', '[a*]*!*@*'):
        op.send(f'MODE {ch} +b {mask}')
        op.wait(f'MODE {ch} +b ')
        assert not can_join(joe, ch), f'{mask} did not ban {joe.nick}'
        op.send(f'MODE {ch} -b {mask}')
        op.wait(f'MODE {ch} -b ')
