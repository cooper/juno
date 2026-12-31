# Oper flags: GRANT, UNGRANT, FOPER, and commands that need a flag.
from lib.harness import *
from lib.common import *

# whether c may use BANS, which needs the list_bans flag
def can_list_bans(c):
    c.send('BANS')
    l = wait_for(c, lambda l: ' 481 ' in l or 'Bans:' in l)
    assert l, f'{c.nick}: no reply to BANS'
    return ' 481 ' not in l

@test
def grant_gives_flags_to_target():
    op = oper('go')
    t = client('gt', A, caps=[])
    w = client('gw', A, caps=[])
    assert not can_list_bans(t), 'BANS allowed before GRANT'
    mo, mt = len(op.log), len(t.log)
    op.send(f'GRANT {t.nick} list_bans')
    l = wait_for(t, lambda l: 'You now have flags' in l)
    assert l and l.endswith(':You now have flags: list_bans'), \
        f'target not given the flags: {t.log[mt:]}'
    assert find(t.log[mt:], umode(t, '+o')) and \
        find(t.log[mt:], lambda l: ' 381 ' in l), \
        f'target not made an IRC operator: {t.log[mt:]}'
    assert whois_oper(w, t.nick), 'target not an IRC operator in WHOIS'
    assert can_list_bans(t), 'target can not use BANS after GRANT'
    assert wait_for(op, lambda l: f'granted flags to {t.nick} ' in l), \
        f'no grant notice: {op.log[mo:]}'
    assert can_list_bans(op) and \
        not find(op.log[mo:], lambda l: 'You now have flags' in l), \
        f"the oper's own flags changed: {op.log[mo:]}"

    # nothing to add, so nothing is announced
    mo = len(op.log)
    op.send(f'GRANT {t.nick} list_bans')
    l = wait_for(op, lambda l: 'Grant:' in l)
    assert l and 'already has' in l, f'GRANT of a flag it has: {op.log[mo:]}'

    # other servers read a '-' prefix as a removal, so GRANT refuses it
    mo, mt = len(op.log), len(t.log)
    op.send(f'GRANT {t.nick} -list_bans')
    l = wait_for(op, lambda l: 'Grant:' in l)
    assert l and 'UNGRANT' in l, f'GRANT of a -flag: {op.log[mo:]}'
    assert can_list_bans(t) and \
        not find(t.log[mt:], lambda l: 'You now have flags' in l), \
        f'target changed by GRANT of a -flag: {t.log[mt:]}'

@test
def ungrant_takes_flags_from_target():
    op = oper('uo')
    t = oper('ut')
    w = client('uw', A, caps=[])
    mo, mt = len(op.log), len(t.log)
    op.send(f'UNGRANT {t.nick} *')
    assert wait_for(t, umode(t, '-o')), f'target not deopered: {t.log[mt:]}'
    assert not whois_oper(w, t.nick), 'target still an IRC operator in WHOIS'
    assert not can_list_bans(t), 'target can still use BANS'
    assert not find(t.log[mt:], lambda l: 'subscribed to' in l), \
        f'deopered target told about its server notices: {t.log[mt:]}'
    assert whois_oper(w, op.nick) and can_list_bans(op), \
        'the oper lost its own flags'
    assert not find(op.log[mo:], lambda l: cmd_of(l) == 'MODE'), \
        f"the oper's own modes changed: {op.log[mo:]}"

    # nothing to remove from a user who never had flags, so nothing is
    # announced
    mo = len(op.log)
    op.send(f'UNGRANT {w.nick} kill')
    l = wait_for(op, lambda l: 'Grant:' in l or 'Ungrant:' in l)
    assert l and "doesn't have" in l, \
        f'UNGRANT of a flag it lacks: {op.log[mo:]}'

    # a later GRANT gives the flags alone, not the server notices it had
    mt = len(t.log)
    op.send(f'GRANT {t.nick} list_bans')
    l = wait_for(t, lambda l: 'You now have flags' in l)
    assert l and l.endswith(':You now have flags: list_bans'), \
        f'target not given the flags again: {t.log[mt:]}'
    assert can_list_bans(t) and \
        not find(t.log[mt:], lambda l: 'subscribed to' in l), \
        f'server notices back after GRANT: {t.log[mt:]}'

@test
def grant_and_ungrant_remote_user():
    op = oper('ro')
    t = client('rt', B, caps=[])
    wa = client('rwa', A, caps=[])
    wb = client('rwb', B, caps=[])
    mo, mt = len(op.log), len(t.log)
    op.send(f'GRANT {t.nick} list_bans')
    l = wait_for(t, lambda l: 'You now have flags' in l)
    assert l and l.endswith(':You now have flags: list_bans'), \
        f'target not given the flags: {t.log[mt:]}'
    assert find(t.log[mt:], lambda l: ' 381 ' in l), \
        f'no RPL_YOUREOPER: {t.log[mt:]}'
    assert wait_for(op, lambda l: f' {t.nick} (' in l
                    and 'gained flags on b.test: list_bans' in l), \
        f'a.test not told about the flags: {op.log[mo:]}'
    for w in (wa, wb):
        assert whois_oper(w, t.nick), \
            f'{w.nick}: target not an IRC operator after GRANT'
    assert can_list_bans(t), 'target can not use BANS after GRANT'

    mo, mt = len(op.log), len(t.log)
    op.send(f'UNGRANT {t.nick} list_bans')
    assert wait_for(t, umode(t, '-o')), f'target not deopered: {t.log[mt:]}'
    assert wait_for(op, lambda l: f' {t.nick} (' in l
                    and 'is no longer an IRC operator' in l), \
        f'a.test not told about the removal: {op.log[mo:]}'
    for w in (wa, wb):
        assert not whois_oper(w, t.nick), \
            f'{w.nick}: target still an IRC operator after UNGRANT'
    assert not can_list_bans(t), 'target can still use BANS after UNGRANT'

@test
def ungrant_all_from_remote_oper():
    # UNGRANT * from a.test takes every flag from an oper on b.test
    op = oper('xo')
    t = oper('xt', B)
    w = client('xw', A, caps=[])
    assert wait_for(op, lambda l: f' {t.nick} (' in l
                    and 'gained flags on b.test' in l), \
        f'a.test not told about the oper: {op.log}'
    mo, mt = len(op.log), len(t.log)
    op.send(f'UNGRANT {t.nick} *')
    assert wait_for(t, umode(t, '-o')), f'target not deopered: {t.log[mt:]}'
    assert wait_for(op, lambda l: f' {t.nick} (' in l
                    and 'is no longer an IRC operator' in l), \
        f'a.test not told about the removal: {op.log[mo:]}'
    assert not whois_oper(w, t.nick), 'target still an IRC operator on a.test'
    assert not can_list_bans(t), 'target can still use BANS'
    assert whois_oper(w, op.nick) and can_list_bans(op), \
        'the oper lost its own flags'

    # a.test knows there is nothing left to remove
    mo = len(op.log)
    op.send(f'UNGRANT {t.nick} *')
    l = wait_for(op, lambda l: 'Grant:' in l or 'Ungrant:' in l)
    assert l and "doesn't have" in l, f'second UNGRANT *: {op.log[mo:]}'

@test
def grant_relayed_through_a():
    # GRANT and UNGRANT on b.test reach servers linked to a.test: the user
    # mode as well as the flags
    ob = oper('bo', B)
    t = client('bt', B, caps=[])
    f = Fake()
    try:
        assert f.ready, f'link failed: {f.log}'
        uid = f.uid(t.nick)
        mine = lambda l: strip_tags(l).startswith(f':{uid} ')
        for cmd, mode, flag in (('GRANT', '+o', 'list_bans'),
                                ('UNGRANT', '-o', '-list_bans')):
            mark = len(f.log)
            ob.send(f'{cmd} {t.nick} list_bans')
            f.wait(lambda l: mine(l) and cmd_of(l) == 'OPER')
            got = [strip_tags(l) for l in f.log[mark:] if mine(l)]
            assert got == [f':{uid} UMODE {mode}', f':{uid} OPER {flag}'], \
                f'{cmd} relayed as {got}'
    finally:
        f.close()

@test
def foper_removal_relayed():
    # a flag removed with FOPER is removed on the user's server, and the
    # OPER it answers with is relayed to other servers as a removal
    t = oper('ft', B)
    f = Fake()
    try:
        assert f.ready, f'link failed: {f.log}'
        uid = f.uid(t.nick)
        f.send(f':9 FOPER {uid} -list_bans')
        l = wait_for(t, lambda l: 'You now have flags' in l)
        assert l and 'list_bans' not in l.split('flags: ', 1)[1].split(), \
            f'flag not removed on b.test: {l}'
        l = f.wait(lambda l: cmd_of(l) == 'OPER'
                   and params_of(l) in (['list_bans'], ['-list_bans']))
        assert l and strip_tags(l) == f':{uid} OPER -list_bans', \
            f'removal relayed as {l!r}'
    finally:
        f.close()

@test
def foper_without_change_is_quiet():
    # a FOPER that changes nothing tells no one
    t = oper('fq', B)
    f = Fake()
    try:
        assert f.ready, f'link failed: {f.log}'
        uid = f.uid(t.nick)
        mt, mf = len(t.log), len(f.log)
        # it has list_bans already. the -kill after it is a change to wait for
        f.send(f':9 FOPER {uid} list_bans', f':9 FOPER {uid} -kill')
        l = wait_for(t, lambda l: 'You now have flags' in l
                     and 'kill' not in l.split('flags: ', 1)[1].split())
        assert l, f'flag not removed on b.test: {t.log[mt:]}'
        got = find(t.log[mt:], lambda l: 'You now have flags' in l)
        assert len(got) == 1, f'told about a FOPER that changed nothing: {got}'
        l = f.wait(lambda l: cmd_of(l) == 'OPER'
                   and params_of(l) in (['list_bans'], ['-kill']))
        assert l and strip_tags(l) == f':{uid} OPER -kill', \
            f'OPER relayed: {f.log[mf:]}'
    finally:
        f.close()

@test
def grant_refused_for_ts6_user():
    # TS6 can't carry flags, so GRANT says so instead of announcing a grant
    # that never happens
    op = oper('so')
    f6 = Fake6()
    try:
        assert f6.ready, f'TS6 link failed: {f6.log}'
        n = nick('grantts')
        now = int(time.time())
        f6.send(f':9ZZ EUID {n} 1 {now} +i u fake.host 127.0.0.9 9ZZGRT001 '
                '* * :Grant', ':9ZZ PING fake6.test')
        assert f6.wait(lambda l: cmd_of(l) == 'PONG'), f'no PONG: {f6.log}'
        mo = len(op.log)
        op.send(f'GRANT {n} list_bans')
        l = wait_for(op, lambda l: 'Grant:' in l)
        assert l and "Can't" in l and 'fake6.test' in l, \
            f'GRANT for a TS6 user: {op.log[mo:]}'
    finally:
        f6.close()

@test
def modules_needs_oper_flag():
    # the list of loaded modules and their versions is for opers only
    c = client('mu', A, caps=[])
    c.send('MODULES Modules')
    l = wait_for(c, lambda l: ' 481 ' in l or 'Loaded IRCd modules' in l)
    assert l and ' 481 ' in l, f'MODULES allowed without the flag: {c.log}'
    op = oper('mo')
    mo = len(op.log)
    op.send('MODULES Modules')
    assert wait_for(op, lambda l: 'End of modules list' in l), \
        f'MODULES refused to an oper: {op.log[mo:]}'
    assert find(op.log[mo:], lambda l: '\x02Modules\x02' in l), \
        f'MODULES Modules not listed: {op.log[mo:]}'
