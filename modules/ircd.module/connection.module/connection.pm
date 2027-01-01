# Copyright (c) 2009-17, Mitchell Cooper
#
# @name:            "ircd::connection"
# @package:         "connection"
# @description:     "represents a connection to the server"
# @version:         ircd->VERSION
#
# @no_bless
# @preserve_sym
#
# @author.name:     "Mitchell Cooper"
# @author.website:  "https://github.com/cooper"
#
package connection;

use warnings;
use strict;
use 5.010;
use parent 'Evented::Object';

use Socket::GetAddrInfo;
use Scalar::Util qw(weaken blessed looks_like_number);
use utils qw(conf v notice broadcast irc_match ref_to_list simplify);

our ($api, $mod, $me, $pool, $conf);

# filters for lines sent to clients, added by modules such as M::Utf8Only.
# name => code reference which is passed the connection and a line and
# returns the line to send.
our %client_filters;

# transports, added by modules such as M::WebSocket, for client connections
# which don't speak raw IRC over the socket. a listen key named after one, like
# wsport for ws, is a port for it. name => hash reference of:
#
#   start           code called with a new connection on the port. it calls
#                   $pool->start_connection once the client's address is known.
#   receive         code called with the connection and the bytes received,
#                   which returns the IRC lines in them, each ending with a
#                   newline, or undef if it closed the connection.
#   send_line       code called with the connection and a line to send to it,
#                   without CRLF.
#   close           code called with the connection when it's done, before
#                   the stream is closed.
#   line_shorter_by how many bytes shorter than the class's max_bytes_line a
#                   line has to be, because it has no CRLF, say.
#
our %transports;

sub init {

    # send unknown command. this is canceled by handlers.
    $pool->on('connection.message' => sub {
        my ($conn, $event, $msg) = @_;

        # ignore things that aren't a big deal.
        return if $msg->command eq 'NOTICE' && ($msg->param(0) || '') eq '*';
        return if $msg->command eq 'PONG' || $msg->command eq 'PING';
        return if looks_like_number($msg->command); # numeric

        # server command unknown.
        if ($conn->server) {
            my ($command, $name) = ($msg->command, $conn->server->name);
            my $proto = $conn->server->{link_type};
            notice(server_protocol_warning =>
                $conn->server->notice_info,
                "sent $command which is unknown by $proto; ignored"
            );
            return;
        }

        $conn->numeric(ERR_UNKNOWNCOMMAND => $msg->raw_cmd);
        return;
    }, name => 'ERR_UNKNOWNCOMMAND', priority => -200, with_eo => 1);
}

# create a new connection
sub new {
    my ($class, $stream) = @_;
    return unless $stream && $stream->{write_handle};

    # check the IP. if the peer has already gone away (e.g. it reset the
    # connection right after it was accepted), there's no address to work
    # with, so don't create a connection at all.
    my $ip = $stream->{write_handle}->peerhost;
    return if !defined $ip;
    $ip = utils::safe_ip(utils::embedded_ipv4($ip) || $ip);

    # create the connection object.
    bless my $conn = {
        stream        => $stream,
        ip            => $ip,
        host          => $ip,
        family        => $stream->write_handle->sockdomain,
        localport     => $stream->write_handle->sockport,
        peerport      => $stream->write_handle->peerport,
        ssl           => $stream->isa('IO::Async::SSLStream'),
        certfp        => _certfp($stream),
        source        => $me->{sid},
        time          => time,
        last_response => time,
        last_command  => time,
        wait          => {}
    }, $class;

    # two initial waits:
    # in clients - one for NICK   (id1), one for USER (id2).
    # in servers - one for SERVER (id1), one for PASS (id2).
    $conn->reg_wait('id1');
    $conn->reg_wait('id2');

    return $conn;
}

# SHA-256 fingerprint of the TLS client certificate, in lowercase hex.
# undef if the connection is not secure or no certificate was offered.
# (always returns one value, since it is used in a hash constructor.)
sub _certfp {
    my $stream = shift;
    my $handle = $stream->write_handle;
    my $fp = $stream->isa('IO::Async::SSLStream') && eval {
        $handle->peer_certificate && $handle->get_fingerprint_bin('sha256')
    };
    return $fp ? unpack('H*', $fp) : undef;
}

# handle incoming data
sub handle {
    my ($conn, $data) = @_;

    # update ping information.
    delete @$conn{'ping_in_air', 'warned_ping'};
    $conn->{last_response} = time;

    # connection is being closed or empty line.
    return if $conn->{goodbye} || !length $data;

    my $name = $conn->type ? $conn->type->name : '(unregistered)';
    D("R[$name] $data") if $::enable_data_debug;

    # create a message.
    my $msg = message->new(
        data            => $data,
        source          => $conn,
        real_message    => 1
    );
    my $cmd = $msg->command;
    return if !length $cmd;

    # client-initiated batches. BATCH, and the lines of an open batch, are
    # handled there.
    return 1 if !$conn->server && $conn->_client_batch($msg);

    # labeled-response: hold everything sent to this connection while the
    # command is handled, so the response can be labeled as a whole.
    $conn->_start_label($msg->tag('label'));

    # connection events.
    my @events = (
        [ message               => $msg ],
        [ "message_${cmd}"      => $msg ]
    );

    # user events.
    if (my $user = $conn->user) {
        push @events, $user->_events_for_message($msg);
        $conn->{last_command} = time
            unless $cmd eq 'PING' || $cmd eq 'PONG';
    }

    # server $PROTO_message events.
    elsif (my $server = $conn->server) {
        my $proto = $server->{link_type};
        push @events, [ $server, "${proto}_message"        => $msg ],
                      [ $server, "${proto}_message_${cmd}" => $msg ];
        $msg->{_physical_server} = $server;
    }

    # fire with safe option.
    my $fire = $conn->prepare(@events)->fire('safe');
    $conn->send_labeled;

    # an exception occurred.
    if (my $e = $fire->exception) {
        my $stopper = $fire->stopper;
        notice(exception => "Error in $cmd from $stopper: $e");
        return;
    }

    return 1;
}

# client-initiated batches
# https://ircv3.net/specs/extensions/client-batch
#
# a client opens a batch with BATCH +ref type [params], tags each of its lines
# with batch=ref, and closes it with BATCH -ref. the lines are held until then,
# and the whole batch goes to the handler of its type, which a module registers
# with ->register_client_batch. only a client with a capability that allows
# one of the registered types can send BATCH; from anyone else, it's an
# unknown command as before.
#
# when something goes wrong, the client gets FAIL BATCH and the rest of the
# batch is dropped: the batch stays open, failed, until it is closed or the
# client sends a line which isn't part of it.
#
# batches can't be nested yet. a batch holds its lines in order, so a nested
# batch could later be held as one of them.
#
# returns true if the message was handled here.
sub _client_batch {
    my ($conn, $msg) = @_;
    my $types = $pool->{client_batch_types} || {};
    my $batch = $conn->{client_batch};

    # no batch is open. BATCH opens one, if the client can send them.
    if (!$batch) {
        return if $msg->command ne 'BATCH';
        return if !grep { $conn->has_cap($_->{cap}) } values %$types;
        $conn->_open_client_batch($msg);
        return 1;
    }

    my $ref = $batch->{ref};
    my $tag = $msg->tag('batch');

    # the end of the open batch.
    if ($msg->command eq 'BATCH' && !defined $tag &&
      ($msg->param(0) // '') eq "-$ref") {
        $conn->_close_client_batch;
        return 1;
    }

    # a line of the open batch.
    if (defined $tag && !ref $tag && $tag eq $ref) {
        return 1 if $batch->{failed};
        if ($msg->command eq 'BATCH') {
            $conn->_fail_client_batch(INVALID_REFTAG =>
                "Batches can't be nested");
            return 1;
        }

        # hold it, unless the batch is too long.
        push @{ $batch->{messages} }, $msg;
        $batch->{bytes} += length $msg->data;
        my $max_lines = $conn->class_max('batch_lines') // 100;
        my $max_bytes = $conn->class_max('batch_bytes') // 65536;
        $conn->_fail_client_batch(TOO_LONG => 'Batch is too long')
            if @{ $batch->{messages} } > $max_lines ||
            $batch->{bytes} > $max_bytes;
        return 1;
    }

    # any other line ends a batch which has already failed, and is handled
    # as usual.
    if ($batch->{failed}) {
        $conn->_end_client_batch;
        return $conn->_client_batch($msg);
    }

    # while a batch is open, it's dropped, and so is the batch.
    $conn->_fail_client_batch(INVALID_REFTAG =>
        "Only lines of batch $ref can be sent until it is closed");
    return 1;
}

# client-initiated batches: BATCH while no batch is open.
sub _open_client_batch {
    my ($conn, $msg) = @_;
    my ($ref, $type, @params) = $msg->params;
    my $label = $msg->tag('label');

    # BATCH -ref with nothing open, or not BATCH +ref at all.
    if (!defined $ref || $ref !~ s/^\+//) {
        $conn->_start_label($label);
        if (!defined $ref) {
            $conn->numeric(ERR_NEEDMOREPARAMS => 'BATCH');
        }
        elsif ($ref =~ s/^-//) {
            $conn->sendfail(BATCH => INVALID_REFTAG => $ref,
                'No such batch is open');
        }
        else {
            $conn->sendfail(BATCH => INVALID_REFTAG => $ref,
                'Reference tag must start with + or -');
        }
        $conn->send_labeled;
        return;
    }

    my $batch = $conn->{client_batch} = {
        ref      => $ref,
        type     => $type,
        params   => \@params,
        msg      => $msg,
        label    => $label,
        messages => [],
        bytes    => 0
    };

    # the lines of a batch which fails here are dropped as well.
    return $conn->_fail_client_batch(INVALID_REFTAG =>
        "Batches can't be nested")
        if defined $msg->tag('batch');
    return $conn->_fail_client_batch(INVALID_REFTAG =>
        'Reference tag may contain only letters, digits and hyphens')
        if $ref !~ m/^[A-Za-z0-9-]+$/;
    return $conn->_fail_client_batch([ ERR_NEEDMOREPARAMS => 'BATCH' ])
        if !defined $type;
    my $handler = $pool->{client_batch_types}{$type};
    return $conn->_fail_client_batch(UNKNOWN_TYPE => $type,
        'Unknown batch type')
        if !$handler || !$conn->has_cap($handler->{cap});

    # a batch left open too long is dropped.
    weaken(my $weak_conn = $conn);
    weaken(my $weak_batch = $batch);
    $batch->{timer} = IO::Async::Timer::Countdown->new(
        delay     => $conn->class_max('batch_secs') // 10,
        on_expire => sub {
            my $conn = $weak_conn or return;
            return if !$weak_batch || !$conn->{client_batch} ||
                $conn->{client_batch} != $weak_batch;
            $conn->_fail_client_batch(TIMEOUT => 'Batch timed out');
        }
    );
    $batch->{timer}->start;
    $::loop->add($batch->{timer});

    # the response, if any, comes when the batch is closed.
    return 1;
}

# client-initiated batches: the end of the open batch. it goes to the handler
# of its type, and the response to it gets the label of the BATCH which opened
# it.
sub _close_client_batch {
    my $conn = shift;
    my $batch = $conn->_end_client_batch or return;
    return if $batch->{failed};

    # the module which handles this type might have been unloaded since.
    $conn->_start_label($batch->{label});
    my $handler = $pool->{client_batch_types}{ $batch->{type} };
    if (!$handler || !$conn->has_cap($handler->{cap})) {
        $conn->sendfail(BATCH => UNKNOWN_TYPE => @$batch{'ref', 'type'},
            'Unknown batch type');
    }
    elsif (!eval { $handler->{code}->($conn, $batch); 1 }) {
        notice(exception => "Error in BATCH $$batch{type}: $@");
    }
    $conn->send_labeled;
    return 1;
}

# client-initiated batches: tell the client why the open batch failed, and
# drop the rest of it. the reply is FAIL BATCH with a code, the context after
# the reference tag, and a description; or a numeric, as an array reference.
sub _fail_client_batch {
    my ($conn, @reply) = @_;
    my $batch = $conn->{client_batch} or return;
    _stop_client_batch_timer($batch);
    @$batch{'failed', 'messages'} = (1, []);

    $conn->_start_label($batch->{label});
    if (ref $reply[0]) {
        $conn->numeric(@{ $reply[0] });
    }
    else {
        my $code = shift @reply;
        $conn->sendfail(BATCH => $code, $batch->{ref}, @reply);
    }
    $conn->send_labeled;
    return;
}

# client-initiated batches: forget the open batch, returning it.
sub _end_client_batch {
    my $conn = shift;
    my $batch = delete $conn->{client_batch} or return;
    _stop_client_batch_timer($batch);
    return $batch;
}

sub _stop_client_batch_timer {
    my $timer = delete shift->{timer} or return;
    $timer->stop;
    $timer->remove_from_parent if $timer->loop;
}

# increase the registration wait count
sub reg_wait {
    my ($conn, $name) = @_;
    $conn->{wait} or return;
    $conn->{wait}{$name} = 1;
}

# decrease the registration wait count
sub reg_continue {
    my ($conn, $name) = @_;
    $conn->{wait} or return;
    delete $conn->{wait}{$name};
    $conn->ready unless scalar keys %{ $conn->{wait} };
}

# called when all waits are complete and registration can continue
sub ready {
    my $conn = shift;
    
    # already ready, or connection has been closed
    return if $conn->{ready} || $conn->{goodbye};

    # check for errors
    if (my $err = $conn->verify) {
        $conn->done($err);
        return;
    }

    # Safe point - ready!
    $conn->fire('ready');

    # must be a user.
    if ($conn->{looks_like_user}) {

        # check if the ident is valid.
        if (!utils::validident($conn->{ident})) {
            $conn->early_reply(NOTICE =>
                ':*** Your username is invalid.');
            $conn->done("Invalid username [$$conn{ident}]");
            return;
        }

        # at this point, if a user by this nick exists, fall back to UID.
        delete $conn->{nick}
            if $pool->lookup_user_nick($conn->{nick});

        # create a new user.
        my $user = $conn->{type} = $pool->new_user(
            %$conn,
            conn                     => $conn,
            $Evented::Object::props  => {},
            $Evented::Object::events => {}
        );

        weaken($user->{conn});
        $conn->fire(user_ready => $user);

        # we notify other servers of the new user in $user->_new_connection
    }

    # must be a server.
    elsif ($conn->{looks_like_server}) {
        my $name = $conn->{name};

        # check if the server is linked already.
        if (my $err = server::protocol::check_new_server(
        $conn->{sid}, $conn->{name}, $me->{name})) {
            notice(connection_invalid => $conn->{ip}, 'Server exists');
            $conn->done($err);
            return;
        }

        # create a new server.
        my $server = $conn->{type} = $pool->new_server(
            %$conn,
            $Evented::Object::props  => {},
            $Evented::Object::events => {}
        );

        weaken($server->{conn} = $conn);
        $conn->fire(server_ready => $server);

        # tell other servers.
        broadcast(new_server => $server);
        $server->fire('initially_propagated');
        $server->{initially_propagated}++;
    }

    $conn->fire(ready_done => $conn->type);
    $conn->type->_new_connection if $conn->user;
    return $conn->{ready} = 1;
}


# verifies the connection is valid. this is checked after the connection
# becomes ready and registration should continue
sub verify {
    my $conn = shift;
    $conn->{verify}++;
    
    # guess what type of connection this is
    $conn->{looks_like_user} //=
        length $conn->{nick} && length $conn->{ident};
    $conn->{looks_like_server} //=
        length $conn->{name};
    my $is_serv = $conn->{looks_like_server};
    my $is_user = $conn->{looks_like_user};
    
    # neither server nor user
    if (!$is_serv && !$is_user) {
        warn 'Connection ->ready called prematurely';
        return 'Alien';
    }

    # [ ssl ] required: plain-text clients can't register.
    # servers share ports with clients, and their links are checked apart.
    if ($is_user && (my $err = $conn->_tls_required_error)) {
        return $err;
    }

    # force class recalculation
    delete $conn->{class_name};
    my $class = $conn->class_name;
    
    # connection matches no class
    return 'Not accepting connections'
        if !$class;

    # users must log in first (SASL, or REGISTER before connecting).
    # FAIL is sent to clients with draft/account-registration even without
    # standard-replies, as REGISTER's replies are.
    if ($is_user && !$conn->{sasl_account} && $conn->account_required) {
        my @fail = ('*', ACCOUNT_REQUIRED =>
            'You must log in to an account to connect to this server');
        $conn->has_cap('draft/account-registration') ?
            $conn->_send_std(FAIL => @fail) :
            $conn->sendfail(@fail);
        return 'Account required';
    }

    # if the connection IP limit has been reached, disconnect.
    my $ip = $conn->ip;
    my $same_ip = scalar grep { $_->{ip} eq $ip } $pool->connections;
    return 'Connections per IP limit exceeded'
        if $same_ip > $conn->class_max('perip');
        
    # if the global user IP limit has been reached, disconnect.
    $same_ip = scalar grep { $_->{ip} && $_->{ip} eq $ip }
        $pool->real_users, $pool->servers;
    return 'Global connections per IP limit exceeded'
        if $same_ip > $conn->class_max('globalperip');
        
        # if the client limit has been reached, hang up.
    my $max_client = $conn->class_max('client');
    if (!$is_serv && scalar $pool->real_local_users >= $max_client) {
        $conn->done('Not accepting clients');
        return;
    }
        
    return; # success
}

# if [ ssl ] required is on and this connection is plain text, the reason it
# is refused, naming the TLS ports to reconnect to. otherwise nothing.
#
# connections from the loopback address are exempt, for bouncers and bots on
# the same machine, unless [ ssl ] localhost_exempt is off.
#
sub _tls_required_error {
    my $conn = shift;
    return if $conn->{ssl} || !conf('ssl', 'required');
    return if conf('ssl', 'localhost_exempt') && _is_loopback($conn->{ip});

    my $reason = 'This server requires TLS';
    my @ports  = tls_client_ports();
    $reason .= sprintf '; reconnect to port%s %s',
        @ports == 1 ? '' : 's', join ', ', @ports
        if @ports;
    return $reason;
}

# true for 127.0.0.0/8 and ::1. IPv4-mapped addresses were already unwrapped
# and a leading colon made safe (::1 is 0::1) when the connection was made.
sub _is_loopback {
    my $ip = shift // return;
    return $ip =~ m/^127\./ || $ip =~ m/^0*::(?:0*:)*0*1$/
        || $ip =~ m/^(?:0+:){7}0*1$/;
}

# the TLS ports clients can connect to: the sslport keys of the listen blocks.
# (prefixed keys like jelpsslport are for server links only.)
sub tls_client_ports {
    my %ports;
    foreach my $addr ($conf->names_of_block('listen')) {
        my $ports = $conf->get(['listen', $addr], 'sslport');
        $ports{$_}++ for ref_to_list($ports);
    }
    return sort { $a <=> $b } keys %ports;
}

# send data
sub send {
    my ($conn, @msg) = @_;

    # check that there is a writable stream.
    return unless $conn->stream;
    return unless $conn->stream->write_handle;
    return if $conn->{goodbye};

    # message objects are serialized for the client, with only the tags
    # it has the capabilities for. servers get them as they are.
    my $client = $conn->server ? undef : $conn;
    my $stamp  = $client && $conn->has_cap('server-time');

    my $name = $conn->type ? $conn->type->name : '(unregistered)';
    foreach my $msg (grep defined, @msg) {
        my $data = blessed $msg ? $msg->data($client) : ref $msg ? $$msg : $msg;
        if ($client) {
            $data = $_->($conn, $data) for values %client_filters;
        }

        # server-time: stamp lines which don't already have a time.
        $data = _add_tag($data, 'time='.message::format_time())
            if $stamp && $data !~ m/^\@(?:\S*;)?time=/;

        # labeled-response: hold the line until the response is complete.
        # lines of a batch which started before the command aren't part of
        # the response, so they're sent now.
        my $labeled = $conn->{labeled};
        if ($labeled && _in_response($labeled, $data)) {
            push @{ $labeled->{lines} }, $data;
            next;
        }

        D("S[$name] $data") if $::enable_data_debug;

        # a transport sends the line its own way.
        if (my $transport = $conn->transport) {
            $transport->{send_line}->($conn, $data);
            next;
        }

        $conn->stream->write("$data\r\n");
    }
}

# send data with a source
sub sendfrom {
    my ($conn, $source) = (shift, shift);
    $conn->send(map {
        blessed $_ ? _with_source($_, $source) : ":$source $_"
    } @_);
}

# a message object with a different source
sub _with_source {
    my ($msg, $source) = @_;
    $msg = $msg->copy;
    $msg->{source} = $source;
    return $msg;
}

# labeled-response: hold everything sent to this connection until
# ->send_labeled, so the response can be labeled as a whole. an empty label is
# the same as none.
sub _start_label {
    my ($conn, $label) = @_;
    $conn->{labeled} = { label => $label, lines => [] }
        if defined $label && !ref $label &&
        length $label && length $label <= 64 &&
        $conn->has_cap('labeled-response') && $conn->has_cap('batch');
}

# labeled-response: send the response to a labeled command. it is a single
# labeled line, several lines in a labeled-response batch, or ACK if the
# command produced no response.
sub send_labeled {
    my $conn = shift;
    my $labeled = delete $conn->{labeled} or return;
    my @lines = @{ $labeled->{lines} };
    my $label = 'label='.message::_escape_value($labeled->{label});
    my $me = ":$$me{name}";

    # no response. if the command was passed on to another server, the
    # response (if any) will come later and can't be labeled.
    if (!@lines) {
        $conn->send("\@$label $me ACK") unless $labeled->{async};
        return;
    }

    # one line.
    return $conn->send(_add_tag($lines[0], $label))
        if @lines == 1;

    # several lines. lines which are part of another batch already belong to
    # it; the start and end of that batch belong to this one.
    my $id = message::new_batch_id();
    $conn->send(
        "\@$label $me BATCH +$id labeled-response",
        (map { m/^\@(?:\S*;)?batch=/ ? $_ : _add_tag($_, "batch=$id") } @lines),
        "$me BATCH -$id"
    );
}

# labeled-response: true if a line sent while a labeled command is handled is
# part of the response. a line of a batch which started before the command
# isn't, and neither is the end of such a batch.
sub _in_response {
    my ($labeled, $data) = @_;
    my $batches = $labeled->{batches} ||= {};
    return if $data =~ m/^\@(?:\S*;)?batch=([^;\s]+)/ && !$batches->{$1};
    my ($sign, $id) = $data =~ m/^(?:\@\S+ +)?:\S+ +BATCH +([+-])(\S+)/
        or return 1;
    return $sign eq '+' ? ($batches->{$id} = 1) : $batches->{$id};
}

# labeled-response: the response to the command being handled, if any, will
# come from another server, so don't acknowledge it.
sub label_async {
    my $labeled = shift->{labeled} or return;
    $labeled->{async}++;
}

# add a tag to a line of data
sub _add_tag {
    my ($data, $tag) = @_;
    return "\@$tag;".substr($data, 1) if substr($data, 0, 1) eq '@';
    return "\@$tag $data";
}

# send data from this server
# JELP SID if server (for compatibility), server name otherwise
sub sendme {
    my $conn = shift;
    my $source =
        $conn->server ? $me->{sid} : $me->{name};
    $conn->sendfrom($source, @_);
}

sub sendnote { shift->sendstd('NOTE', @_) }
sub sendwarn { shift->sendstd('WARN', @_) }
sub sendfail { shift->sendstd('FAIL', @_) }

# send a standard reply.
# $conn->sendstd($type, $command, $code, @context, $description)
# https://ircv3.net/specs/extensions/standard-replies
sub sendstd {
    my ($conn, $type, $command, $code, @context) = @_;
    my $desc = pop @context;
    return if $conn->server || !length $code || !length $desc;

    # if client has no such cap, send a server notice instead
    if (!$conn->has_cap('standard-replies')) {
        $conn->server_notice($command // '*' => "$code: $desc");
        return;
    }

    $conn->_send_std($type, $command, $code, @context, $desc);
}

# send a standard reply defined by the specification of a capability.
# it is sent only to clients with that capability, which implies support for
# standard replies.
sub sendstd_cap {
    my ($conn, $cap, $type, $command, $code, @context) = @_;
    return if $conn->server || !$conn->has_cap($cap);
    $conn->_send_std($type, $command, $code, @context);
}

# context parameters can't be empty, have spaces, or start with a colon;
# those are replaced with '*' to keep the others in place.
sub _send_std {
    my ($conn, $type, $command, $code, @context) = @_;
    my $desc = pop @context;
    @context = map { length && !m/\s/ && !m/^:/ ? $_ : '*' } @context;
    $conn->sendme(message->new(
        command  => $type,
        params   => [ length $command ? $command : '*', $code, @context, $desc ],
        sentinel => 1
    ));
}

sub server_notice {
    my $conn = shift;
    return $conn->user->server_notice(@_)
        if $conn->user;
    my $cmd = ucfirst $_[0];
    my $msg = defined $_[1] ? "*** \2$cmd:\2 $_[1]" : $_[0];
    $conn->sendme("NOTICE * :$msg");
}

sub stream { shift->{stream}                }   # IO::Async::Stream
sub sock   { shift->stream->{write_handle}  }   # IO::Socket::IP
sub ip     { shift->{ip}                    }   # IP address

# send a command to a possibly unregistered connection
sub early_reply {
    my ($conn, $cmd) = (shift, shift);
    my $target = ($conn->user || $conn)->{nick} // '*';
    $conn->sendme("$cmd $target @_");
}

# terminates the connection, quitting the associated user or server, if any
sub done {
    my ($conn, $reason) = @_;
    return if $conn->{goodbye};
    L("Closing connection from $$conn{ip}: $reason");
    $conn->_end_client_batch;

    # a user or server is associated with the connection.
    if ($conn->type && !$conn->type->{did_quit}) {

        # share this quit with the children.
        broadcast(quit => $conn, $reason)
            if $conn->type->{initially_propagated} &&
            !$conn->{killed};

        # tell user.pm or server.pm that the connection is closed.
        $conn->type->quit($reason);
        $conn->type->{did_quit}++;

    }

    # this is safe because ->send() is safe now.
    $conn->send("ERROR :Closing Link: $$conn{host} ($reason)");
    $conn->send_labeled;

    # a transport might have something to send before the stream closes.
    if (my $transport = $conn->transport) {
        $transport->{close}->($conn);
    }

    # remove from connection the pool if it's still there.
    # if the connection has reserved a nick, release it.
    my $r = defined $conn->{nick} ?
        $pool->nick_in_use($conn->{nick}) : undef;
    $pool->release_nick($conn->{nick}) if $r && $r == $conn;
    $pool->delete_connection($conn, $reason) if $conn->{pool};

    # will close it WHEN the buffer is empty
    # (if the stream still exists).
    $conn->stream->close_when_empty
        if $conn->stream && $conn->stream->write_handle;

    # destroy these references, just in case.
    delete $conn->type->{conn} if $conn->type;
    delete $conn->{$_} foreach qw(type location server stream);

    # prevent confusion if buffer spits out more data.
    delete $conn->{ready};
    $conn->{goodbye}++;

    # fire done event, then
    # delete all callbacks to dispose of any possible
    # looping references within them.
    $conn->fire(done => $reason);
    $conn->clear_futures;
    $conn->delete_all_events;

    return 1;
}

# sends a numeric
# this is used mostly for unregistered connections
# user->numeric() is preferred for users
sub numeric {
    my ($conn, $const, @response) = (shift, shift);

    # does not exist.
    if (!$pool->numeric($const)) {
        L("attempted to send nonexistent numeric $const");
        return;
    }

    my ($num, $val, $allowed) = @{ $pool->numeric($const) };

    # CODE reference for numeric response.
    if (ref $val eq 'CODE') {
        $allowed or L("$const only allowed for users") and return;
        @response = $val->($conn, @_);
    }

    # formatted string.
    else {
        @response = sprintf $val, @_;
    }

    # ignore registered servers.
    return if $conn->server;

    # send.
    my $nick = ($conn->user || $conn)->{nick} // '*';
    $conn->sendme("$num $nick $_") foreach @response;

    return 1;
}

# send RPL_ISUPPORT to a client, registered or not. with batch and
# draft/extended-isupport, the lines are sent in a draft/isupport batch, and
# no 005 is ever sent outside of one.
# https://ircv3.net/specs/extensions/extended-isupport
sub send_isupport {
    my $conn = shift;
    return if $conn->server;
    my ($num, $code) = @{ $pool->numeric('RPL_ISUPPORT') || [] };
    return if ref $code ne 'CODE';

    my $source = ":$$me{name}";
    my $nick   = ($conn->user || $conn)->{nick} // '*';
    my @lines  = map "$source $num $nick $_", $code->($conn->user || $conn);
    return if !@lines;

    if ($conn->has_cap('batch') && $conn->has_cap('draft/extended-isupport')) {
        my $id = message::new_batch_id();
        @lines = (
            "$source BATCH +$id draft/isupport",
            (map _add_tag($_, "batch=$id"), @lines),
            "$source BATCH -$id"
        );
    }

    $conn->send(@lines);
    return 1;
}

# the transport the connection came in on, if it isn't raw IRC.
# see %transports above.
sub transport {
    my $conn = shift;
    my $name = $conn->{transport} // return;
    return $transports{$name};
}

# what protocols might this be, according to the port?
sub possible_protocols {
    my ($conn, @protos) = shift;
    
    # established server
    return $conn->{link_type}
        if defined $conn->{link_type};
        
    # established user
    return 'client'
        if $conn->user;
        
    # unregistered client, so we have to guess based on the port.
    # client connections are currently permitted on all ports,
    # and JELP connections are permitted on all ports which are not
    # explicitly associated with another linking protocol.
    my $port = $conn->{localport};
    return ('client', $ircd::listen_protocol{$port} || 'jelp');
}

# could this connection be protocol?
sub possibly_protocol {
    my ($conn, $proto) = @_;
    return grep { $_ eq $proto } $conn->possible_protocols;
}

# returns the protocol associated with this connection
# ONLY IF it is absolutely certain (due to a dedicated port or registered
# client or server), undef otherwise
sub protocol {
    my @protos = shift->possible_protocols;
    return $protos[0] if @protos == 1;
    return undef;
}

####################
### CAPABILITIES ###
####################

# has a capability
sub has_cap {
    my ($obj, $flag) = (shift, lc shift);
    return unless $obj->{cap_flags};
    foreach my $f (@{ $obj->{cap_flags} }) {
        return 1 if $f eq $flag;
    }
    return;
}

# add a capability
sub add_cap {
    my ($obj, @flags) = (shift, map { lc } @_);
    foreach my $flag (@flags) {
        next if $obj->has_cap($flag);
        push @{ $obj->{cap_flags} ||= [] }, $flag;
    }
    return 1;
}

# remove a capability
sub remove_cap {
    my ($obj, @flags) = (shift, map { lc } @_);
    return unless $obj->{cap_flags};
    my %all_flags = map { $_ => 1 } @{ $obj->{cap_flags} };
    delete @all_flags{@flags};
    @{ $obj->{cap_flags} } = keys %all_flags;
}

#############
### FLAGS ###
#############

# flag list
sub flags {
    my $obj = shift;
    return @{ $obj->{flags} || [] };
}

# has a flag
sub has_flag {
    my ($obj, $flag) = @_;
    foreach ($obj->flags) {
        return 1 if $_ eq $flag;
        return 1 if $_ eq 'all';
    }
    return;
}

# add flags
sub add_flags {
    my $obj = shift;
    my $their_flags = $obj->{flags} ||= [];

    # weed out duplicates
    my %has   = map  { $_ => 1   } $obj->flags;
    my @flags = grep { !$has{$_} } simplify(@_);
    return unless @flags;

    # add the flags
    push @$their_flags, @flags;

    # return the flags that were added
    return @flags;
}

# remove flags
sub remove_flags {
    my $obj = shift;
    my $their_flags = $obj->{flags} or return;
    my %remove = map { $_ => 1 } @_;
    my (@new, @removed);
    foreach my $flag (@$their_flags) {
        if ($remove{$flag}) {
            push @removed, $flag;
            next;
        }
        push @new, $flag;
    }
    @$their_flags = @new;
    return @removed;
}

# clear all flags
sub clear_flags {
    my $obj = shift;
    return $obj->remove_flags($obj->flags);
}

###############
### CLASSES ###
###############

our %class_cache;

# fetch connection class options
#
# my %opts = $conn->class_conf
# my $val  = $conn->class_conf($key)
# my %opts = connection::class_conf($class)
# my $val  = connection::class_conf($class, $key)
#
sub class_conf {
    my ($conn, $key) = @_;
    
    # determine class name
    my $class = blessed $conn ? $conn->class_name : $conn;
    if (!$class) {
        return if !$key;
        return undef;
    }
    
    # check for cached version
    my %h;
    if (my $cached = $class_cache{$class}) {
        %h = %$cached;
    }
    
    # fetch from config
    else {
        %h = $conf->hash_of_block([ 'class', $class ]);
        my $extends = $h{extends} || 'default';
        undef $extends if $class eq 'default';
        if ($extends) {
            %h = (class_conf($extends), %h);
            $h{priority}++;
        }
        $class_cache{$class} = \%h;
    }
    
    return $h{$key} if $key;
    return %h;
}

# fetch connection class limits
sub class_max {
    my ($conn, $name) = @_;
    
    # prefer the one defined in the class if possible
    my $max = $conn->class_conf("max_$name");
    return $max if defined $max;
    
    # fall back to the one defined in [limit]
    # this likely comes from default.conf
    return conf('limit', $name);
}

# true if the connection must be logged in to register as a user. the class's
# require_account, on or off, wins over the one in [users].
sub account_required {
    my $conn = shift;
    my %class = $conn->class_conf;
    return exists $class{require_account} ?
        $class{require_account} : conf('users', 'require_account');
}

# true if every user must log in to connect, whatever their class. this is
# for draft/ACCOUNTREQUIRED before registration, when the class isn't known
# yet. if any class lets users in without an account, the token is left out
# until registration; the spec allows that, as the FAIL still tells clients.
sub account_required_for_all {
    conf('users', 'require_account') or return;
    foreach my $class ($conf->names_of_block('class')) {
        my %class = class_conf($class);
        next if $class{requires_oper};
        return if exists $class{require_account} && !$class{require_account};
    }
    return 1;
}

# fetch flags for a class
# connection::class_flags($class, $type)
sub class_flags {
    my ($class, $type) = @_;
    my %h = class_conf($class);
    return grep { $h{$_} && s/^\Q$type\E_// } keys %h;
}

# returns the class name for the connection
sub class_name {
    my $conn = shift;
    return $conn->{class_name} if $conn->{class_name};
    
    # determine the class
    my ($class_chosen, $class);
    foreach my $maybe ($conf->names_of_block('class')) {
        my $class_ref = { class_conf($maybe) };
        my @used_bits;
        
        # skip oper classes here
        next if $class_ref->{requires_oper};
        
        # find allowed server and user masks
        my @servers = ref_to_list($class_ref->{allow_servers});
        my @users   = ref_to_list($class_ref->{allow_users});
        my @conns   = ref_to_list($class_ref->{allow_anons});
        
        # server
        if (@servers) {
            next if !$conn->{looks_like_server};
            
            # neither hostname nor IP match
            next if !irc_match($conn->{host}, @servers)
                 && !irc_match($conn->{ip},   @servers);
                 
            push @used_bits, @servers;
        }
        
        # user
        elsif (@users) {
            next if !$conn->{looks_like_user};
            
            # neither user@hostname nor user@IP match
            my $prefix = ($$conn{ident} // '*').'@';
            next if !irc_match($prefix.$conn->{host}, @users)
                 && !irc_match($prefix.$conn->{ip},   @users);
                 
            push @used_bits, @users;
        }
        
        # unregistered connection
        elsif (@conns) {
            
            # neither hostname nor IP match
            next if !irc_match($conn->{host}, @conns)
                 && !irc_match($conn->{ip},   @conns);
                 
            push @used_bits, @conns;
        }
        
        # class has no allow options
        else {
            L("'$maybe' has none of allow_anons, allow_users, allow_servers");
            next;
        }
        
        # nothing matched
        next if !@used_bits;

        # determine priority
        my $priority = $class_ref->{priority} += _get_priority(@used_bits);
        
        # current chosen one has higher priority
        if ($class_chosen) {
            next if $class_chosen->{priority} > $priority;
        
            # equal priorities...
            L("'$class' and '$maybe' have same priority! ($priority)")
                if $class_chosen->{priority} == $priority;
        }
        
        $class_chosen = $class_ref;
        $class = $maybe;
    }
    
    D("Using class '$class' for $$conn{ip}");
    return $conn->{class_name} = $class;
}

sub _get_priority {
    my @chars = map { split // } @_;
    return scalar grep { $_ ne '*' && $_ ne '?' } @chars;
}

###############
### FUTURES ###
###############

# add a future which represents a pending operation related to the connection.
# it will automatically be removed when it completes or fails.
sub adopt_future {
    my ($conn, $name, $f) = @_;
    $conn->{futures}{$name} = $f;
    weaken(my $weak_conn = $conn);
    $f->on_ready(sub { $weak_conn->abandon_future($name) });
}

# remove a future. this is only necessary if you want to cancel a future which
# has not finished. however, calling it with an expired one produces no error.
sub abandon_future {
    my ($conn, $name) = @_;
    my $f = delete $conn->{futures}{$name} or return;
    $f->cancel; # it may already be canceled, but that's ok
}

# clear all futures associated with a connection.
sub clear_futures {
    my $conn = shift;
    my $count = 0;
    $conn->{futures} or return $count;
    foreach my $name (keys %{ $conn->{futures} }) {
        $conn->abandon_future($name);
        $count++;
    }
    return $count;
}

#############
### TYPES ###
#############

# user or server associated with this connection
sub type { shift->{type} }

# user associated with this connection, if any
sub user {
    my $type = shift->type;
    blessed $type && $type->isa('user') or return;
    return $type;
}

# server associated with this connection, if any
sub server {
    my $type = shift->type;
    blessed $type && $type->isa('server') or return;
    return $type;
}

$mod
