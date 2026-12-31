# Batches sent by clients (client-batch, #314). BatchTest registers the
# juno.test/echo batch type, which clients with juno.test/batch can send. When one
# is closed, the server describes it in notices. test/run.sh sets batch_lines to 5
# and batch_secs to 2.
from lib.harness import *
from lib.common import *

BATCH_CAPS = ['batch', 'labeled-response', 'standard-replies', 'message-tags',
              'juno.test/batch']

class batch_module:
    def __enter__(s):
        s.o = client('bm', caps=[])
        s.o.send('OPER admin test')
        s.o.wait(' 381 ')
        s.o.send('MODLOAD BatchTest')
        s.o.read(1.5)
        return s

    def __exit__(s, *exc):
        s.o.send('MODUNLOAD BatchTest')
        s.o.read(1.5)

def batch_client(base):
    c = client(base, caps=BATCH_CAPS)
    assert 'juno.test/batch' in c.acked, f'juno.test/batch not acked: {c.acked}'
    return c

# the parameters of the FAIL lines
def fails(lines):
    return [params_of(l)[:-1] for l in lines if cmd_of(l) == 'FAIL']

# the messages a client got by PRIVMSG or NOTICE
def texts(lines, cmd='PRIVMSG'):
    return [params_of(l)[1] for l in lines if cmd_of(l) == cmd]

@test
def client_batch_held_until_closed():
    with batch_module():
        c, t = batch_client('cb'), client('cbt', caps=[])
        c.send('@label=b1 BATCH +abc juno.test/echo p1 p2')
        c.send(f'@batch=abc PRIVMSG {t.nick} :one')
        c.send(f'@batch=abc;+x=y NOTICE {t.nick} :two words')
        early = c.read(1)
        assert not early, f'reply before the batch was closed: {early}'
        c.send('BATCH -abc')
        ls = c.read(1.5)

        # the response is labeled with the label of the opening BATCH
        start = find(ls, lambda l: cmd_of(l) == 'BATCH' and
                     'labeled-response' in l)
        assert start and tags_of(start[0]).get('label') == 'b1', \
            f'response not labeled: {ls}'
        ref = params_of(start[0])[0][1:]
        notes = [params_of(l)[1] for l in ls if cmd_of(l) == 'NOTICE' and
                 tags_of(l).get('batch') == ref]
        assert notes == ['batch abc juno.test/echo p1 p2',
                         f'PRIVMSG {t.nick} one',
                         f'NOTICE {t.nick} two words'], f'batch seen as {notes}'

        # the handler got the lines; they weren't handled one by one
        got = t.read(0.5)
        assert not texts(got) and not texts(got, 'NOTICE'), \
            f'lines of the batch were delivered: {got}'

@test
def client_batch_needs_capability():
    with batch_module():
        c, t = client('cbn', caps=['batch', 'message-tags']), client('cbnt')
        c.send('BATCH +abc juno.test/echo')
        ls = c.read(1.5)
        assert [cmd_of(l) for l in ls] == ['421'], f'BATCH without the cap: {ls}'

        # and a line tagged with that batch is just a line
        c.send(f'@batch=abc PRIVMSG {t.nick} :hi')
        assert texts(t.read(1.5)) == ['hi'], 'not delivered'

@test
def client_batch_malformed_refs():
    with batch_module():
        c, t = batch_client('cbm'), client('cbmt', caps=[])
        c.send('BATCH +a_b juno.test/echo')
        c.send(f'@batch=a_b PRIVMSG {t.nick} :invalid ref')
        c.send('BATCH -a_b')
        c.send('BATCH -nope')
        c.send('BATCH abc juno.test/echo')
        c.send('@batch=x BATCH +inner juno.test/echo')
        c.send(f'@batch=inner PRIVMSG {t.nick} :nested')
        c.send('BATCH -inner')
        c.send(f'PRIVMSG {t.nick} :after')
        ls = c.read(1.5)
        assert fails(ls) == [['BATCH', 'INVALID_REFTAG', 'a_b'],
                             ['BATCH', 'INVALID_REFTAG', 'nope'],
                             ['BATCH', 'INVALID_REFTAG', 'abc'],
                             ['BATCH', 'INVALID_REFTAG', 'inner']], \
            f'FAILs: {ls}'
        assert not texts(ls, 'NOTICE'), f'a batch was handled: {ls}'
        got = texts(t.read(1))
        assert got == ['after'], f'delivered: {got}'

@test
def client_batch_unknown_type():
    with batch_module():
        c, t = batch_client('cbu'), client('cbut', caps=[])
        c.send('@label=u1 BATCH +t1 juno.test/nope x')
        c.send(f'@batch=t1 PRIVMSG {t.nick} :unknown type')
        c.send('BATCH -t1')
        ls = c.read(1.5)
        assert fails(ls) == [['BATCH', 'UNKNOWN_TYPE', 't1', 'juno.test/nope']], \
            f'FAILs: {ls}'
        fail = find(ls, lambda l: cmd_of(l) == 'FAIL')[0]
        assert tags_of(fail).get('label') == 'u1', f'FAIL not labeled: {fail}'
        assert not find(ls, lambda l: cmd_of(l) in ('ACK', 'NOTICE')), \
            f'the rest of the batch got a reply: {ls}'
        assert not texts(t.read(0.5)), 'lines of the batch were delivered'

@test
def client_batch_timeout():
    with batch_module():
        c, t = batch_client('cbt'), client('cbtt', caps=[])
        c.send('@label=to BATCH +slow juno.test/echo')
        c.send(f'@batch=slow PRIVMSG {t.nick} :held')
        l = c.wait(' FAIL ')
        assert fails([l]) == [['BATCH', 'TIMEOUT', 'slow']], f'no TIMEOUT: {l}'
        assert tags_of(l).get('label') == 'to', f'TIMEOUT not labeled: {l}'

        # the rest of it is dropped, and the next batch works
        c.send(f'@batch=slow PRIVMSG {t.nick} :late')
        c.send('BATCH -slow')
        c.send('BATCH +ok juno.test/echo')
        c.send('BATCH -ok')
        ls = c.read(1.5)
        assert not fails(ls), f'FAILs: {ls}'
        assert texts(ls, 'NOTICE') == ['batch ok juno.test/echo'], \
            f'next batch: {ls}'
        assert not texts(t.read(0.5)), 'lines of the batch were delivered'

@test
def client_batch_stray_lines():
    with batch_module():
        c, t = batch_client('cbs'), client('cbst', caps=[])

        # a line without the batch tag
        c.send('BATCH +s1 juno.test/echo')
        c.send(f'@batch=s1 PRIVMSG {t.nick} :held')
        c.send(f'PRIVMSG {t.nick} :stray')
        c.send(f'@batch=s1 PRIVMSG {t.nick} :after the stray line')
        c.send('BATCH -s1')

        # a line of another batch, and a nested batch
        c.send('BATCH +s2 juno.test/echo')
        c.send(f'@batch=other PRIVMSG {t.nick} :other batch')
        c.send('BATCH -s2')
        c.send('BATCH +s3 juno.test/echo')
        c.send('@batch=s3 BATCH +s4 juno.test/echo')
        c.send('BATCH -s3')

        # and then lines are handled as usual
        c.send(f'PRIVMSG {t.nick} :normal again')
        ls = c.read(1.5)
        assert fails(ls) == [['BATCH', 'INVALID_REFTAG', 's1'],
                             ['BATCH', 'INVALID_REFTAG', 's2'],
                             ['BATCH', 'INVALID_REFTAG', 's3']], f'FAILs: {ls}'
        assert not texts(ls, 'NOTICE'), f'a batch was handled: {ls}'
        got = texts(t.read(1))
        assert got == ['normal again'], f'delivered: {got}'

@test
def client_batch_too_long():
    with batch_module():
        c = batch_client('cbl')
        c.send('BATCH +big juno.test/echo')
        for i in range(6):
            c.send(f'@batch=big PRIVMSG {c.nick} :line {i}')
        c.send('BATCH -big')
        ls = c.read(1.5)
        assert fails(ls) == [['BATCH', 'TOO_LONG', 'big']], f'FAILs: {ls}'
        assert not texts(ls, 'NOTICE') and not texts(ls), \
            f'the batch was handled: {ls}'
