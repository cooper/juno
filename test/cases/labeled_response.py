# labeled-response.
from lib.harness import *

@test
def labeled_response_ack_and_batch():
    a = client('la', A, caps=ALL)
    b = client('lb', A, caps=['message-tags'])
    # single response line: PONG
    a.send('@label=one PING :abc')
    l1 = a.read(1)
    pong = find(l1, lambda l: 'PONG' in l)
    assert pong and tags_of(pong[0]).get('label') == 'one', f'PING label: {l1}'
    # echo carries the label
    a.send(f'@label=two PRIVMSG {b.nick} :hi')
    l2 = a.read(1)
    e = find(l2, lambda l: 'PRIVMSG' in l)
    assert e and tags_of(e[0]).get('label') == 'two', f'echo label: {l2}'
    # receiver must not see label
    lb = b.read(0.5)
    assert all('label' not in tags_of(l) for l in lb), lb
    # multi-line response -> batch
    a.send(f'@label=three WHOIS {b.nick}')
    l3 = a.read(1)
    starts = find(l3, lambda l: ' BATCH +' in l or strip_tags(l).startswith('BATCH +') or ('BATCH' in l and 'labeled-response' in l))
    assert starts and tags_of(starts[0]).get('label') == 'three' and 'labeled-response' in starts[0], f'batch: {l3}'
    ref = re.search(r'BATCH \+(\S+)', starts[0]).group(1)
    inner = find(l3, lambda l: tags_of(l).get('batch') == ref)
    assert len(inner) >= 2, f'batched lines: {l3}'
    assert find(l3, lambda l: f'BATCH -{ref}' in l), f'no batch end: {l3}'
    # no response -> ACK (PONG from client produces nothing)
    a.send('@label=four PONG :x')
    l4 = a.read(1)
    ack = find(l4, lambda l: ' ACK' in l or strip_tags(l).startswith('ACK') or cmd_of(l) == 'ACK')
    assert ack and tags_of(ack[0]).get('label') == 'four', f'ACK: {l4}'

@test
def labeled_response_not_without_cap():
    a = client('ln', A, caps=['message-tags', 'batch'])
    a.send('@label=x PING :abc')
    l1 = a.read(1)
    assert all('label' not in tags_of(l) for l in l1), l1

@test
def labeled_response_empty_label_ignored():
    a = client('le', A, caps=ALL)
    a.send('@label= PING :abc')
    a.send('@label= PONG :abc')
    l1 = a.read(1)
    assert find(l1, lambda l: cmd_of(l) == 'PONG'), l1
    assert all('label' not in tags_of(l) for l in l1), f'empty label used: {l1}'
    assert not find(l1, lambda l: cmd_of(l) == 'ACK'), l1

@test
def labeled_response_leaves_out_earlier_batches():
    # the end of a batch which started before a labeled command isn't put in
    # the labeled-response batch
    op = client('lo', A, caps=ALL)
    op.send('OPER admin test')
    ch = f'#lo{next(_n)}'
    join(ch, op)
    f = Fake()
    try:
        now = int(time.time())
        f.send(f':9 BURST {now}',       # no ENDBURST, so the netjoin stays open
               f':9 UID 9ac {now} + fakejoin u fake.host fake.host 127.0.0.9 :Fake',
               f':9ac JOIN {ch} {now}')
        lo = drain(op)[0]
        start = find(lo, lambda l: cmd_of(l) == 'BATCH' and 'netjoin' in l)
        assert start, f'no netjoin batch: {lo}'
        ref = re.search(r'BATCH \+(\S+)', start[0]).group(1)
        op.send('@label=sq SQUIT fake.test :bye')
        lo = drain(op)[0]
        end = find(lo, lambda l: cmd_of(l) == 'BATCH' and f'-{ref}' in l)
        assert end and 'batch' not in tags_of(end[0]), \
            f'netjoin end in the labeled batch: {lo}'
    finally:
        f.close()
