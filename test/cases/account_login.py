# Logging in to built-in accounts (PLAIN, OAUTHBEARER, EXTERNAL) and CERTFP.
from lib.harness import *
from lib.accounts import *

@test
def account_mechanisms_offered():
    need_c()
    s = raw(C_PORT)
    s.sendall(b'CAP LS 302\r\n')
    ls = raw_read(s, 1)
    assert find(ls, lambda l: ' LS ' in l and 'sasl=EXTERNAL,OAUTHBEARER,PLAIN' in l), \
        f'sasl value on c.test: {ls}'

@test
def account_plain_login():
    need_c()
    s, ls = c_sasl('PLAIN')
    assert 'AUTHENTICATE +' in ls, f'no empty challenge: {ls}'
    ls = authenticate(s, '\0alice\0app-password-1')
    assert numerics(ls, '900') and 'alice' in numerics(ls, '900')[0], f'no RPL_LOGGEDIN: {ls}'
    assert numerics(ls, '903'), f'no RPL_SASLSUCCESS: {ls}'
    assert 'uid=alice,ou=people,dc=example,dc=test' in LDAP_BINDS, LDAP_BINDS

    # still logged in once registered
    s.sendall(b'CAP END\r\n')
    ls = raw_read(s, 1.5)
    me = params_of(numerics(ls, '001')[0])[0]
    s.sendall(f'WHOIS {me}\r\n'.encode())
    ls = raw_read(s, 1)
    assert find(numerics(ls, '330'), lambda l: params_of(l)[2] == 'alice'), \
        f'not logged in after registering: {ls}'

@test
def account_plain_wrong_password():
    need_c()
    s, ls = c_sasl('PLAIN')
    ls = authenticate(s, '\0alice\0wrong')
    assert numerics(ls, '904') and not numerics(ls, '900', '903'), ls

@test
def account_plain_authzid_must_match():
    need_c()
    s, ls = c_sasl('PLAIN')
    ls = authenticate(s, 'bob\0alice\0app-password-1')
    assert numerics(ls, '904') and not numerics(ls, '900'), ls

@test
def account_plain_long_message():
    need_c()
    s, ls = c_sasl('PLAIN')
    ls = authenticate(s, '\0longpw\0' + LONG_PASSWORD)
    assert numerics(ls, '903'), f'chunked PLAIN failed: {ls}'

@test
def account_secrets_not_logged():
    need_c()
    if not C_LOG:
        raise Skip('no c.test log')
    with open(C_LOG, 'rb') as fh:
        log = fh.read().decode('utf-8', 'replace')
    for secret in ('app-password-1', 'juno-secret', 'good-token'):
        assert secret not in log, f'{secret} is in the log'

@test
def account_oauthbearer_login():
    need_c()
    s, ls = c_sasl('OAUTHBEARER')
    assert 'AUTHENTICATE +' in ls, ls
    ls = authenticate(s, 'n,,\x01auth=Bearer good-token\x01\x01')
    assert find(numerics(ls, '900'), lambda l: 'alice' in l), ls
    assert numerics(ls, '903'), ls

@test
def account_oauthbearer_other_allowed_client():
    # a token another allowed client got logs in too: one account everywhere
    need_c()
    s, ls = c_sasl('OAUTHBEARER')
    ls = authenticate(s, 'n,a=bob,\x01auth=Bearer app-token\x01\x01')
    assert find(numerics(ls, '900'), lambda l: 'bob' in l), ls

@test
def account_oauthbearer_rejected():
    need_c()
    for token in ('other-token', 'old-token', 'nonsense'):
        s, ls = c_sasl('OAUTHBEARER')
        ls = authenticate(s, f'n,,\x01auth=Bearer {token}\x01\x01')
        err = b64('{"status":"invalid_token"}')
        assert f'AUTHENTICATE {err}' in ls, f'{token}: no error challenge: {ls}'
        assert not numerics(ls, '900', '903'), f'{token} logged in: {ls}'
        s.sendall(b'AUTHENTICATE AQ==\r\n')
        ls = raw_read(s, 1)
        assert numerics(ls, '904'), f'{token}: no ERR_SASLFAIL: {ls}'

@test
def account_unknown_mechanism():
    need_c()
    s, ls = c_sasl('SCRAM-SHA-256')
    assert find(numerics(ls, '908'), lambda l: 'EXTERNAL,OAUTHBEARER,PLAIN' in l), ls
    assert numerics(ls, '904'), ls

@test
def account_external_without_certificate():
    need_c()
    s, ls = c_sasl('EXTERNAL')
    assert numerics(ls, '904'), ls

@test
def account_reauthenticate():
    need_c()
    c = C(nick('ra'), C_PORT, caps=['sasl', 'account-notify'])
    c.send('AUTHENTICATE PLAIN')
    c.wait('AUTHENTICATE +')
    c.send('AUTHENTICATE ' + b64('\0alice\0app-password-1'))
    c.wait(' 903 ')
    c.send('AUTHENTICATE PLAIN')
    c.wait('AUTHENTICATE +')
    c.send('AUTHENTICATE ' + b64('\0bob\0app-password-2'))
    l = c.wait(' 900 ')
    assert 'bob' in l, l
    c.send(f'WHOIS {c.nick}')
    l = c.wait(' 330 ')
    assert params_of(l)[2] == 'bob', l

ACCT_FP = hashlib.sha256(b'a test certificate').hexdigest()

@test
def account_certfp_commands():
    need_c()
    anon = C(nick('ca'), C_PORT)
    anon.send(f'CERTFP ADD {ACCT_FP}')
    assert 'logged in' in anon.wait('NOTICE'), anon.log[-3:]

    c = c_alice()
    c.send(f'CERTFP ADD {ACCT_FP}')
    assert 'Added' in c.wait(ACCT_FP), c.log[-3:]
    c.send('CERTFP ADD nothex')
    assert 'not a certificate' in c.wait('NOTICE'), c.log[-3:]
    c.send('CERTFP LIST')
    ls = c.read(1)
    assert find(ls, lambda l: ' 760 ' in l and params_of(l)[1:3] == ['alice', ACCT_FP]), ls
    assert find(ls, lambda l: ' 761 ' in l), ls
