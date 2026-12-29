# Account administration: listing, showing and deleting accounts.
from lib.harness import *
from lib.common import *
from lib.accounts import *

def c_log_size():
    with open(C_LOG, 'rb') as f:
        return len(f.read())

def c_log_since(pos):
    with open(C_LOG, 'rb') as f:
        return f.read()[pos:].decode('utf-8', 'replace')

@test
def account_admin_needs_the_flag():
    need_e()
    c = client('an', C_PORT)
    for sub in ('LIST', 'SHOW alice', 'DELETE alice'):
        c.send(f'ACCOUNTS {sub}')
        l = wait_for(c, lambda l: ' 481 ' in l or 'Accounts:' in l)
        assert l and ' 481 ' in l, f'ACCOUNTS {sub} without the flag: {l}'
    e = client('an', E_PORT)
    for x in (c, e):
        for cmd in ('LIST', 'INFO alice', 'DROP alice'):
            ls = said(x, f'PRIVMSG NickServ :{cmd}', 'oper flag')
            assert find(ls, lambda l: 'need the accounts oper flag' in l), \
                f'NickServ {cmd} without the flag: {ls}'
    assert plain_ok(C_PORT, 'alice', 'app-password-1'), 'alice is gone'

@test
def account_admin_list_and_show():
    need_e()
    c, act = c_new_account('ls', email='someone@example.org')
    fp = hashlib.sha256(act.encode()).hexdigest()
    c.send(f'CERTFP ADD {fp}')
    c.wait(fp)
    pos = c_log_size()
    o = oper('al', C_PORT)

    ls = said(o, f'ACCOUNTS LIST {act}', 'matching')
    assert f'{act}: password, 1 certificate; logged in from 1 client' in ls, ls
    assert f'1 account matching {act}' in ls, ls
    ls = said(o, 'ACCOUNTS LIST nobody-*', 'matching')
    assert '0 accounts matching nobody-*' in ls, ls

    ls = said(o, f'ACCOUNTS SHOW {act}', 'End of account')
    assert find(ls, lambda l: l.startswith('Registered: ') and
                l.endswith(' from 127.0.0.1 on c.test')), ls
    for want in ('Email: someone@example.org', 'Certificates: 1',
                 f'Logged in: 1 client: {c.nick} (c.test)',
                 'Oper blocks: none', "Directory: doesn't have it"):
        assert want in ls, f'{want!r} not in {ls}'
    assert find(ls, lambda l: l.startswith(f'Certificate: {fp}, added ')), ls

    ls = said(o, 'ACCOUNTS SHOW carol', 'End of account')
    for want in ('Local password: none', 'Oper blocks: byaccount',
                 'Directory: has it'):
        assert want in ls, f'{want!r} not in {ls}'

    # NickServ, from the other server
    e = oper('al', E_PORT)
    ls = said(e, f'PRIVMSG NickServ :INFO {act}', 'End of account')
    assert 'Email: someone@example.org' in ls, ls
    ls = said(e, f'PRIVMSG NickServ :LIST {act}', 'matching')
    assert f'1 account matching {act}' in ls, ls

    log = c_log_since(pos)
    assert f'{o.nick} ' in log and f'listed accounts matching {act}' in log, log[-800:]
    assert f'looked up account {act}' in log, log[-800:]

@test
def account_delete_logs_out_everywhere():
    need_e()
    c, act = c_new_account('dl')
    e = logged_in('dl', E_PORT, act)
    w = client('dw', E_PORT)
    assert whois_account(w, e.nick), 'not logged in on e.test'
    o = oper('dl', C_PORT)
    pos = c_log_size()

    ls = said(o, f'ACCOUNTS DELETE {act}', 'logged out')
    assert f'Account {act} deleted; 2 clients logged out' in ls, ls
    c.wait(' 901 ')
    e.wait(' 901 ')
    assert not whois_account(w, e.nick), 'still logged in on e.test'
    assert not whois_account(w, c.nick), 'still logged in on c.test'
    assert not plain_ok(C_PORT, act, 'hunter2hunter2'), 'the password still works'
    assert f'deleted account {act} (2 logged out)' in c_log_since(pos)

    # the name is held back, and what's left says when it went
    _, _, ls = register(C_PORT, f'{act} * hunter2hunter2')
    assert reg_reply(ls, 'BAD_ACCOUNT_NAME'), f'registered again at once: {ls}'
    ls = said(o, f'ACCOUNTS SHOW {act}', 'End of account')
    assert 'Local password: none' in ls and 'Logged in: no' in ls, ls
    assert find(ls, lambda l: l.startswith('Deleted: ') and o.nick in l), ls
    ls = said(o, f'ACCOUNTS DELETE {act}', 'known here')
    assert f'No account {act} is known here' in ls, ls

@test
def account_delete_deopers():
    # carol is in the directory, and both servers oper her by account.
    need_e()
    s, me, ls = c_register_as('carol', 'app-password-3')
    assert numerics(ls, '381'), f'not opered on c.test: {ls}'
    e = logged_in('do', E_PORT, 'carol', 'app-password-3')
    assert find(e.log + e.read(1), lambda l: ' 381 ' in l), \
        f'not opered on e.test: {e.log[-5:]}'

    o = oper('do', E_PORT)
    ls = said(o, 'PRIVMSG NickServ :DROP carol', 'left in the directory')
    assert 'carol was left in the directory: there is no registration hook ' \
        'to remove it with, so it can still log in there' in ls, ls
    ls = raw_read(s, 2)
    assert numerics(ls, '901'), f'not logged out on c.test: {ls}'
    assert find(ls, lambda l: cmd_of(l) == 'MODE' and params_of(l) == [me, '-o']), \
        f'not deopered on c.test: {ls}'
    e.wait(' 901 ')
    assert find(e.log + e.read(1), umode(e, '-o')), f'not deopered on e.test: {e.log[-5:]}'
    w = client('dw', C_PORT)
    assert not whois_oper(w, me) and not whois_oper(w, e.nick)

    # still in the directory, so she can log in again
    s, me, ls = c_register_as('carol', 'app-password-3')
    assert numerics(ls, '381'), f'not opered after logging in again: {ls}'

@test
def account_delete_while_split():
    need_e()
    c, act = c_new_account('sp')
    e = logged_in('sp', E_PORT, act)
    o = oper('sp', C_PORT)

    # split from e.test's side, so it doesn't link again until it's told to
    eo = oper('sp', E_PORT)
    eo.send('SQUIT c.test :split for a test')
    end = time.time() + 10
    while time.time() < end and linked(C_PORT, 'e.test', nick('lw')):
        time.sleep(0.5)
    assert not linked(C_PORT, 'e.test', nick('lw')), 'e.test did not split'
    pos = c_log_size()
    try:
        ls = said(o, f'ACCOUNTS DELETE {act}', 'logged out')
        assert f'Account {act} deleted; 1 client logged out' in ls, ls
        c.wait(' 901 ')
        assert whois_account(eo, e.nick), 'logged out on e.test while split'
    finally:
        eo.send('CONNECT c.test')

    # once it's back, its client is logged out: e.test hears of the deletion
    # in the burst, and c.test sees the client still logged in to it.
    e.wait(' 901 ', t=20)
    w = client('dw', C_PORT)
    assert not whois_account(w, e.nick)

@test
def account_owner_drop():
    need_c()
    c, act = c_new_account('od')
    pos = c_log_size()
    ls = said(c, f'PRIVMSG NickServ :DROP {act} wrong-password', 'Wrong password')
    assert 'Wrong password' in ls, ls
    assert plain_ok(C_PORT, act, 'hunter2hunter2'), 'deleted with a wrong password'
    ls = said(c, 'PRIVMSG NickServ :DROP alice app-password-1', 'logged in to')
    assert 'You can only delete the account you are logged in to' in ls, ls
    assert plain_ok(C_PORT, 'alice', 'app-password-1'), 'alice is gone'

    c.send(f'PRIVMSG NickServ :DROP {act} hunter2hunter2')
    c.wait(' 901 ', t=8)
    assert not plain_ok(C_PORT, act, 'hunter2hunter2'), 'the password still works'
    log = c_log_since(pos)
    assert f'gave the wrong password to delete account {act}' in log, log[-800:]
    assert f'deleted account {act} (1 logged out)' in log, log[-800:]
    assert 'wrong-password' not in log and 'hunter2hunter2' not in log, \
        'a password is in the log'

@test
def account_delete_asks_the_hook():
    # c.test with the fake registration hook: deleting asks it to remove the
    # account from the directory, and says so when it won't.
    need_c()
    if not HOOK_PORT:
        raise Skip('no fake registration hook')
    with open(c_conf()) as f:
        original = f.read()
    hooked = original.replace('[ accounts ]', '[ accounts ]\n'
        f"    register_url    = 'http://127.0.0.1:{HOOK_PORT}/register'\n"
        "    register_secret = 'hook-secret'")
    o = oper('dh', C_PORT)
    try:
        c_rehash(o.sock, hooked)
        _, act = c_new_account('gone')
        _, kept = c_new_account('keep')
        ls = said(o, f'ACCOUNTS DELETE {act}', 'directory')
        assert f'{act} was removed from the directory' in ls, ls
        info, good = HOOK_CALLS[-1]
        assert good and info == {'action': 'delete', 'account': act,
                                 'server': 'c.test'}, HOOK_CALLS[-1]
        ls = said(o, f'ACCOUNTS DELETE {kept}', 'directory')
        assert f'{kept} was left in the directory: That one stays' in ls, ls
    finally:
        c_rehash(o.sock, original)
