# Accounts kept in step between servers.
from lib.harness import *
from lib.common import *
from lib.accounts import *

@test
def account_sync_register_and_certfp():
    # registered on e.test, logged in to on c.test, and a certificate added
    # on c.test shows up on e.test.
    need_e()
    e = client('sy', E_PORT, caps=['draft/account-registration'])
    act = nick('sy')
    e.send(f'REGISTER {act} * hunter2hunter2')
    e.wait(' 900 ', t=8)
    c = logged_in('sy', C_PORT, act)
    fp = hashlib.sha256(act.encode()).hexdigest()
    c.send(f'CERTFP ADD {fp}')
    c.wait(fp)
    o = oper('sy', E_PORT)
    end = time.time() + 5
    while time.time() < end:
        ls = said(o, f'ACCOUNTS SHOW {act}', 'End of account')
        if 'Certificates: 1' in ls:
            break
        time.sleep(0.5)
    assert 'Certificates: 1' in ls, f'certificate not on e.test: {ls}'
    assert find(ls, lambda l: l.startswith('Registered: ') and
                l.endswith(' on e.test')), ls

    # the password changed on c.test works on e.test
    said(c, 'PRIVMSG NickServ :SET PASSWORD changed-on-c', 'changed')
    time.sleep(0.5)
    assert plain_ok(E_PORT, act, 'changed-on-c'), 'new password not on e.test'
    assert not plain_ok(E_PORT, act, 'hunter2hunter2'), 'old password still works'

@test
def account_sync_delete_from_other_server():
    need_e()
    c, act = c_new_account('sd')
    o = oper('sd', E_PORT)
    ls = said(o, f'ACCOUNTS DELETE {act}', 'logged out')
    assert f'Account {act} deleted; 1 client logged out' in ls, ls
    c.wait(' 901 ')
    time.sleep(0.5)
    assert not plain_ok(C_PORT, act, 'hunter2hunter2'), 'still works on c.test'
    _, _, ls = register(C_PORT, f'{act} * hunter2hunter2')
    assert reg_reply(ls, 'BAD_ACCOUNT_NAME'), f'not held on c.test: {ls}'

@test
def account_sync_both_sides_of_a_split():
    # each side registers the same name during a split. once they're back,
    # the older registration wins on both, and whoever logged in to the
    # other one is logged out.
    need_e()
    act = nick('ss')
    eo = oper('ss', E_PORT)
    eo.send('SQUIT c.test :split for a test')
    end = time.time() + 10
    while time.time() < end and linked(C_PORT, 'e.test', nick('lw')):
        time.sleep(0.5)
    assert not linked(C_PORT, 'e.test', nick('lw')), 'e.test did not split'
    try:
        c = client('ss', C_PORT, caps=['draft/account-registration'])
        c.send(f'REGISTER {act} * older-password')
        c.wait(' 900 ', t=8)
        time.sleep(1.2)
        e = client('ss', E_PORT, caps=['draft/account-registration'])
        e.send(f'REGISTER {act} * newer-password')
        e.wait(' 900 ', t=8)
    finally:
        eo.send('CONNECT c.test')
    e.wait(' 901 ', t=20)
    time.sleep(1)
    assert plain_ok(E_PORT, act, 'older-password'), 'older one lost on e.test'
    assert not plain_ok(E_PORT, act, 'newer-password'), 'newer one kept on e.test'
    assert plain_ok(C_PORT, act, 'older-password'), 'older one lost on c.test'
    assert whois_account(client('sw', E_PORT), c.nick), 'c.test client logged out'
