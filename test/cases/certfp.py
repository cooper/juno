# Certificate fingerprints relayed between servers.
from lib.harness import *

FP = 'ab' * 32      # a SHA-256 certificate fingerprint, in lowercase hex

def whois_certfp(c, n):
    c.send(f'WHOIS {n}')
    return find(c.read(1.5), lambda l: ' 276 ' in l)

@test
def certfp_from_ts6_in_whois_and_relayed():
    # ENCAP CERTFP is stored, shown to opers in WHOIS on both servers, and
    # sent to JELP servers after the UID in a burst
    oa = client('ca', A, caps=[])
    ob = client('cb', B, caps=[])
    nb = client('cn', B, caps=[])
    for o in (oa, ob):
        o.send('OPER admin test')
        o.wait(' 381 ')
    f6 = Fake6()
    try:
        assert f6.ready, f'TS6 link failed: {f6.log}'
        n = nick('certts')
        now = int(time.time())
        f6.send(f':9ZZ EUID {n} 1 {now} +i u fake.host 127.0.0.9 9ZZCFP001 * * :Cert',
                f':9ZZCFP001 ENCAP * CERTFP :{FP}')
        time.sleep(1)
        for o in (oa, ob):
            w = whois_certfp(o, n)
            assert w and w[0].endswith(f':has client certificate fingerprint {FP}'), \
                f'{o.nick}: no RPL_WHOISCERTFP: {w}'
        w = whois_certfp(nb, n)
        assert not w, f'RPL_WHOISCERTFP shown to a non-oper: {w}'
        f = Fake()
        try:
            f.read(1)
            uid = f.uid(n)
            ui = find(f.log, lambda l: cmd_of(l) == 'USERINFO'
                      and strip_tags(l).startswith(f':{uid} '))
            assert ui and tags_of(ui[0]).get('certfp') == FP, \
                f'no USERINFO certfp in the JELP burst: {ui}'
        finally:
            f.close()
    finally:
        f6.close()

@test
def certfp_from_jelp_bursted_to_ts6():
    # a certfp learned with USERINFO follows the user's EUID in a TS6 burst
    f = Fake()
    try:
        n = nick('certjelp')
        now = int(time.time())
        f.send(f':9 BURST {now}',
               f':9 UID 9cf {now} + {n} u fake.host fake.host 127.0.0.9 :Cert',
               f'@certfp={FP} :9cf USERINFO',
               f':9 ENDBURST {now}')
        time.sleep(1)
        f6 = Fake6()
        try:
            assert f6.ready, f'TS6 link failed: {f6.log}'
            f6.read(1)
            log = f6.log
            euid = [i for i, l in enumerate(log)
                    if cmd_of(l) == 'EUID' and params_of(l)[0] == n]
            assert euid, f'no EUID for {n}: {log}'
            uid6 = params_of(log[euid[0]])[7]
            cert = [i for i, l in enumerate(log)
                    if l == f':{uid6} ENCAP * CERTFP :{FP}']
            assert cert and cert[0] > euid[0], \
                f'no ENCAP CERTFP after the EUID: {log[euid[0]:]}'
        finally:
            f6.close()
    finally:
        f.close()
