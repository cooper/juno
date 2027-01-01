# Copyright (c) 2026, Mitchell Cooper
#
# @name:            "Health"
# @package:         "M::Health"
# @description:     "health and metrics endpoint for monitoring"
#
# @author.name:     "Mitchell Cooper"
# @author.website:  "https://github.com/cooper"
#
package M::Health;

use warnings;
use strict;
use 5.010;

use IO::Async::Listener;
use IO::Async::Stream;
use IO::Async::Timer::Countdown;
use JSON ();
use POSIX ();
use Scalar::Util qw(blessed weaken);
use utils qw(conf v);

our ($api, $mod, $pool, $conf, $me);

# the listener, the address it listens on, and the requests being answered
my ($listener, $listening, %streams);

# a request must arrive within this many seconds and fit in this many bytes
my $request_timeout = 5;
my $request_max     = 8192;

sub init {

    # count every line this server reads, from clients and servers alike.
    # the count is kept in the pool, so it survives reloads.
    $pool->on('connection.message' => \&count_message,
        name     => 'health.count',
        priority => 2000,
        with_eo  => 1
    );

    # the address or port might change in a rehash.
    $pool->on(rehash_after => \&start_listening, 'health.rehash');

    start_listening();
    return 1;
}

sub void {
    stop_listening();
    return 1;
}

#################
### LISTENING ###
################################################################################

# listen where [ health ] says to, if it has a port.
# nothing changes if that's where it already listens.
sub start_listening {
    my $port = conf('health', 'port');
    my $addr = conf('health', 'address') // '127.0.0.1';
    my $ipv6 = utils::looks_like_ipv6($addr);
    my $key  = $port ? ($ipv6 ? "[$addr]:$port" : "$addr:$port") : '';
    return if $key eq ($listening // '');
    stop_listening();
    return if !$port;

    # not an IRC listener: ircd's are the ones with an l_key, and it only
    # configures those, so a rehash doesn't make this one take IRC clients.
    my $l = $listener = IO::Async::Listener->new(on_stream => \&on_stream);
    $listening = $key;
    $::loop->add($l);

    my $f = eval { $::loop->listen(
        addr => {
            family   => $ipv6 ? 'inet6' : 'inet',
            socktype => 'stream',
            port     => $port,
            ip       => $addr
        },
        listener => $l
    ) };
    if (!$f) {
        L("Health endpoint can't listen on $key: $@");
        stop_listening();
        return;
    }

    # keep the future until it's ready.
    $l->{health_future} = $f;
    $f->on_ready(sub {
        my $f = shift;
        delete $l->{health_future};
        if (my $err = $f->failure) {
            L("Health endpoint can't listen on $key: $err");
            stop_listening() if $listener && $listener == $l;
            return;
        }
        L("Health endpoint listening on $key");
    });
}

# stop listening, and drop any requests being answered.
sub stop_listening {
    if ($listener) {
        $listener->close if $listener->read_handle;
        $::loop->remove($listener) if $listener->loop;
    }
    $_->close_now for values %streams;
    %streams = ();
    undef $listener;
    undef $listening;
}

# a monitor connected. read its request, answer it, and hang up.
sub on_stream {
    my (undef, $stream) = @_;
    my $answered;
    $stream->configure(
        on_read => sub {
            my ($stream, $buffer, $eof) = @_;
            return 0 if $answered;

            # the request ends with an empty line.
            if ($$buffer =~ m/\r?\n\r?\n/) {
                $answered = 1;
                $stream->write(respond($$buffer));
                $stream->close_when_empty;
            }
            elsif (length $$buffer > $request_max || $eof) {
                $answered = 1;
                $stream->close_now;
            }
            $$buffer = '' if $answered;
            return 0;
        },
        on_read_error  => sub { shift->close_now },
        on_write_error => sub { shift->close_now },
        on_closed      => sub { delete $streams{ shift() } }
    );
    $streams{$stream} = $stream;
    $::loop->add($stream);

    # a request that takes too long is dropped.
    weaken(my $weak = $stream);
    my $timer = IO::Async::Timer::Countdown->new(
        delay     => $request_timeout,
        on_expire => sub { $weak->close_now if $weak }
    );
    $stream->add_child($timer);
    $timer->start;
}

# the HTTP response to a request.
sub respond {
    my $request = shift;
    my ($method, $path) = split ' ', ($request =~ m/^([^\r\n]*)/)[0] // '';
    $path //= '';
    $path =~ s/\?.*//s;

    return http(405, 'text/plain', "Only GET and HEAD are allowed\n",
        'Allow: GET, HEAD')
        if !$method || ($method ne 'GET' && $method ne 'HEAD');

    my ($status, $type, $body);
    if ($path eq '/health') {
        my $stats = stats();
        ($status, $type) = ($stats->{status} eq 'ok' ? 200 : 503,
            'application/json');
        $body = JSON->new->canonical->pretty->utf8->encode($stats);
    }
    elsif ($path eq '/metrics') {
        ($status, $type) = (200, 'text/plain; version=0.0.4');
        $body = metrics(stats());
    }
    else {
        ($status, $type, $body) = (404, 'text/plain', "Try /health or /metrics\n");
    }

    my $response = http($status, $type, $body);
    $response =~ s/\r\n\r\n.*/\r\n\r\n/s if $method eq 'HEAD';
    return $response;
}

my %reasons = (
    200 => 'OK',
    404 => 'Not Found',
    405 => 'Method Not Allowed',
    503 => 'Service Unavailable'
);

sub http {
    my ($status, $type, $body, @headers) = @_;
    return join "\r\n",
        "HTTP/1.0 $status $reasons{$status}",
        "Content-Type: $type",
        'Content-Length: '.length($body),
        'Cache-Control: no-store',
        'Connection: close',
        @headers,
        '', $body;
}

##################
### STATISTICS ###
################################################################################

# count a line read from a connection.
sub count_message {
    my $count = $pool->{health_messages} //= { total => 0, per_sec => {} };
    my $now   = int time;
    $count->{total}++;
    $count->{per_sec}{$now}++;

    # forget seconds over a minute old.
    if (($count->{pruned} // 0) != $now) {
        $count->{pruned} = $now;
        delete @{ $count->{per_sec} }{
            grep { $_ < $now - 60 } keys %{ $count->{per_sec} }
        };
    }
}

# lines read per second, over the last full minute.
sub messages_per_second {
    my $count = $pool->{health_messages} or return 0;
    my $now   = int time;
    my $sum   = 0;
    $sum += $count->{per_sec}{$_} // 0 for $now - 60 .. $now - 1;
    return 0 + sprintf '%.2f', $sum / 60;
}

# bytes waiting to be written to a stream. IO::Async has no method for this,
# so its write queue is read directly; anything unexpected there counts as 0.
sub sendq_bytes {
    my $stream = shift;
    return 0 if !blessed $stream || ref $stream->{writequeue} ne 'ARRAY';
    my $bytes = 0;
    foreach my $writer (@{ $stream->{writequeue} }) {
        my $data = eval { $writer->data };
        $bytes += length $data if defined $data && !ref $data;
    }
    return $bytes;
}

# the resident memory of this process in bytes, or undef if it isn't known.
sub memory_bytes {
    if (open my $fh, '<', '/proc/self/statm') {
        my (undef, $pages) = split ' ', scalar(<$fh>) // '';
        my $page_size = POSIX::sysconf(POSIX::_SC_PAGESIZE()) || 4096;
        return $pages * $page_size if $pages;
    }
    my $kb = `ps -o rss= -p $$ 2>/dev/null` // '';
    return $kb =~ m/(\d+)/ ? $1 * 1024 : undef;
}

# everything the endpoint reports. there is nothing in here about any user.
sub stats {
    my $now = time;

    # links: every server there's a connect block for.
    my (%links, $down);
    foreach my $name ($conf->names_of_block('connect')) {
        my $server = $pool->lookup_server_name($name);
        my $conn   = $server && $server->conn;
        my $auto   = conf(['connect', $name], 'autoconnect') ? 1 : 0;
        $links{$name} = {
            connected   => $conn ? JSON::true : JSON::false,
            autoconnect => $auto ? JSON::true : JSON::false,
            sendq       => $conn ? sendq_bytes($conn->stream) : 0
        };
        $down++ if $auto && !$conn;
    }

    # send queues of every connection.
    my ($sendq, $sendq_max) = (0, 0);
    foreach my $conn ($pool->connections) {
        my $bytes = sendq_bytes($conn->stream);
        $sendq += $bytes;
        $sendq_max = $bytes if $bytes > $sendq_max;
    }

    my @users   = $pool->real_users;
    my @servers = $pool->servers;
    my $count   = $pool->{health_messages} || {};
    return {
        status       => $down ? 'degraded' : 'ok',
        server       => $me->name,
        version      => v('VERSION'),
        uptime       => int($now - v('START')),
        since_reload => int($now - (v('LOADED') // v('START'))),
        users        => {
            local    => 0 + grep($_->is_local, @users),
            global   => 0 + @users
        },
        connections  => 0 + (() = $pool->connections),
        channels     => 0 + (() = $pool->channels),
        servers      => {
            total    => 0 + @servers,
            linked   => 0 + grep($_->conn, @servers)
        },
        links        => \%links,
        messages     => {
            total      => $count->{total} // 0,
            per_second => messages_per_second()
        },
        sendq        => { total => $sendq, max => $sendq_max },
        memory       => memory_bytes()
    };
}

# the same numbers in the Prometheus text format.
sub metrics {
    my $s = shift;
    my @out;
    my $metric = sub {
        my ($name, $type, $help, @values) = @_;
        push @out, "# HELP juno_$name $help", "# TYPE juno_$name $type";
        while (my ($labels, $value) = splice @values, 0, 2) {
            push @out, "juno_$name$labels ".($value // 'NaN');
        }
    };
    my $label = sub {
        my ($key, $value) = @_;
        $value =~ s/(["\\])/\\$1/g;
        $value =~ s/\n/\\n/g;
        return qq({$key="$value"});
    };
    my @links = sort keys %{ $s->{links} };

    $metric->(up => gauge => 'Whether the server is answering (always 1)',
        '' => 1);
    $metric->(healthy => gauge => 'Whether every autoconnect link is up',
        '' => $s->{status} eq 'ok' ? 1 : 0);
    $metric->(uptime_seconds => gauge => 'Seconds since the server started',
        '' => $s->{uptime});
    $metric->(seconds_since_reload => gauge =>
        'Seconds since the server code was last reloaded, or started',
        '' => $s->{since_reload});
    $metric->(users => gauge => 'Users on this server and on the network',
        $label->(scope => 'local')  => $s->{users}{local},
        $label->(scope => 'global') => $s->{users}{global});
    $metric->(connections => gauge =>
        'Connections to this server, registered or not',
        '' => $s->{connections});
    $metric->(channels => gauge => 'Channels on the network',
        '' => $s->{channels});
    $metric->(servers => gauge => 'Servers on the network, including this one',
        '' => $s->{servers}{total});
    $metric->(linked_servers => gauge => 'Servers linked to this one directly',
        '' => $s->{servers}{linked});
    $metric->(link_up => gauge => 'Whether a configured link is connected',
        map { $label->(link => $_) => $s->{links}{$_}{connected} ? 1 : 0 }
        @links);
    $metric->(link_sendq_bytes => gauge =>
        'Bytes waiting to be sent to a linked server',
        map { $label->(link => $_) => $s->{links}{$_}{sendq} } @links);
    $metric->(messages_received_total => counter =>
        'Lines read from clients and servers',
        '' => $s->{messages}{total});
    $metric->(messages_per_second => gauge =>
        'Lines read per second, over the last minute',
        '' => $s->{messages}{per_second});
    $metric->(sendq_bytes => gauge =>
        'Bytes waiting to be sent, over all connections',
        '' => $s->{sendq}{total});
    $metric->(sendq_max_bytes => gauge =>
        'The most bytes waiting to be sent to one connection',
        '' => $s->{sendq}{max});
    $metric->(memory_bytes => gauge => 'Resident memory of the server process',
        '' => $s->{memory});

    return join("\n", @out)."\n";
}

$mod
