# Copyright (c) 2016, Mitchell Cooper
#
# Created on Mitchells-Mac-mini.local
# Thu Jun 19 18:05:23 EDT 2014
# Capabilities.pm
#
# @name:            'Base::Capabilities'
# @package:         'M::Base::Capabilities'
# @description:     'provides an interface for client capabilities'
#
# @depends.modules+ 'API::Methods'
#
# @author.name:     'Mitchell Cooper'
# @author.website:  'https://github.com/cooper'
#
package M::Base::Capabilities;

use warnings;
use strict;
use 5.010;

our ($api, $mod, $pool, $me);

sub init {

    # methods for managing capabilities
    $mod->register_module_method($_) or return for qw(
        register_capability enable_capability
        disable_capability set_capability_value
        register_client_batch
    );

    # we support cap-notify internally
    register_capability($mod, undef, 'cap-notify');

    # on unload, void capabilities
    $api->on('module.unload' => \&on_unload, 'void.capabilities');

    # methods for monitoring changes to capabilities. these will still
    # exist even when this module is unloaded (which is desired)
    *pool::capability_change_start = *_capability_change_start;
    *pool::capability_change_end   = *_capability_change_end;

    return 1;
}

sub register_capability {
    my ($mod, $event, $name, %opts) = @_;
    my $cap = \%opts;
    $name = lc $name;

    # add to the pool
    $pool->register_cap($mod->name, $name, $cap) or return;
    $mod->list_store_add('capabilities', $name);
    $pool->fire(capability_registered => $cap);
    D("Registered '$name'");

    # set the initial value
    set_capability_value($mod, undef, $name, $cap->{value})
        if length $cap->{value};

    # auto-enable
    enable_capability($mod, undef, $name)
        unless $cap->{manual_enable};

    return 1;
}

# register a type of batch which clients can send (client-batch).
#
#   $mod->register_client_batch('draft/multiline',
#       cap  => 'draft/multiline',
#       code => sub { my ($conn, $batch) = @_; ... }
#   );
#
# a client can open one if it has the capability. when the batch is closed,
# the code gets the connection and the whole batch: a hash reference with
# ref, type, params (an array reference of the parameters after the type),
# msg (the BATCH message which opened it) and messages (an array reference of
# the message objects in it, in order). the response to it is labeled as a
# whole. see connection::_client_batch().
sub register_client_batch {
    my ($mod, $event, $type, %opts) = @_;
    if (!length $opts{cap} || ref $opts{code} ne 'CODE') {
        L("client batch '$type' needs a capability and code");
        return;
    }
    if ($pool->{client_batch_types}{$type}) {
        L("client batch '$type' is already registered");
        return;
    }
    $pool->{client_batch_types}{$type} = {
        %opts,
        type => $type,
        cap  => lc $opts{cap}
    };
    $mod->list_store_add('client_batches', $type);
    D("Registered client batch '$type'");
    return 1;
}

sub set_capability_value {
    my ($mod, $event, $name, $new_value) = @_;
    my $cap = $pool->has_cap($name) or return;

    # set the new value
    my $old_value  = $cap->{value};
    $cap->{value}  = $new_value;
    $pool->fire(capability_value_changed => $cap, $old_value, $new_value);

    # don't need to advertise any changes if the cap is not enabled
    return 1 if !$cap->{enabled};
    return 1 if $pool::monitoring_cap_changes;

    # NEW updates the value for clients which can see values
    _cap_notify(NEW => 1, [ $name, $new_value ]);
}

sub enable_capability {
    my ($mod, $event, $name) = @_;
    my $cap = $pool->has_cap($name) or return;

    # mark as enabled, unless it is already
    return if $cap->{enabled};
    $cap->{enabled}++;
    $pool->fire(capability_enabled => $cap);
    D("Enabled '$name'");

    return 1 if $pool::monitoring_cap_changes;

    # notify clients with cap-notify
    do_cap_new([ $name, $cap->{value} ]);
}

sub disable_capability {
    my ($mod, $event, $name, $no_delete) = @_;
    my $cap = $pool->has_cap($name) or return;

    # mark as disabled, unless it is already
    return if !$cap->{enabled};
    delete $cap->{enabled} unless $no_delete;
    $pool->fire(capability_disabled => $cap);
    D("Disabled '$name'");

    return 1 if $pool::monitoring_cap_changes;

    # notify clients with cap-notify, and remove it from all clients
    do_cap_del($name);
}

sub _capability_change_start {
    my $pool = shift;
    $pool::monitoring_cap_changes++;

    # remember the state of each capability.
    my %enabled = map {
        my $cap = $pool->has_cap($_);
        $_ => { enabled => $cap->{enabled}, value => $cap->{value} }
    } $pool->capabilities;

    return \%enabled;
}

# do not use this directly; use it
sub _capability_change_end {
    my ($pool, $previously_enabled) = @_;
    my (@new, @del, @changed);
    undef $pool::monitoring_cap_changes;

    # now go through each of the enabled capabilities.
    foreach my $name ($pool->capabilities) {
        my $new_cap = $pool->has_cap($name);
        my $old_cap = delete $previously_enabled->{$name};

        # this was not enabled before.
        if (!$old_cap || !$old_cap->{enabled}) {
            push @new, [ $name, $new_cap->{value} ]
                if $new_cap->{enabled};
            next;
        }

        # this was enabled before but is not anymore.
        if (!$new_cap->{enabled}) {
            push @del, $name;
            next;
        }

        # the value has changed.
        if (($new_cap->{value} // '') ne ($old_cap->{value} // '')) {
            push @changed, [ $name, $new_cap->{value} ];
            next;
        }

        # otherwise, nothing has changed.
    }

    # anything still left in $previously_enabled has been deleted.
    push @del, grep { $previously_enabled->{$_}{enabled} }
        keys %$previously_enabled;

    # send to clients with cap-notify.
    do_cap_del(@del) if @del;
    do_cap_new(@new) if @new;
    _cap_notify(NEW => 1, @changed) if @changed;
}

# advertise new capabilities, given as names or [ name, value ].
sub do_cap_new {
    my @new = @_ or return;
    _cap_notify(NEW => 0, @new);
}

# advertise that capabilities are no longer available. this happens before
# they are removed from clients, so cap-notify itself can be deleted.
sub do_cap_del {
    my @del = @_ or return;
    _cap_notify(DEL => 0, @del);
    $_->remove_cap(@del) for $pool->connections;
}

# send CAP NEW or DEL to every client with cap-notify, including those still
# negotiating. values are only for clients with CAP version 302, and with
# $only_302, only they get it at all.
sub _cap_notify {
    my ($subcmd, $only_302, @caps) = @_;
    foreach my $conn ($pool->connections) {
        next if $conn->server || !$conn->has_cap('cap-notify');
        my $v302 = ($conn->{cap_version} || 0) >= 302;
        next if $only_302 && !$v302;
        my @list = map {
            my ($name, $value) = ref $_ ? @$_ : $_;
            $value = cap_value($conn, $name, $value) if $v302;
            $v302 && length $value ? "$name=$value" : $name;
        } @caps;
        $conn->early_reply(CAP => "$subcmd :@list");
    }
    return 1;
}

# a capability's value as a connection sees it. a capability can have a
# value_for callback, called with the connection and the value, to change it.
sub cap_value {
    my ($conn, $name, $value) = @_;
    my $cap = $pool->has_cap($name);
    return $value if !defined $value || !$cap || !$cap->{value_for};
    return $cap->{value_for}->($conn, $value);
}

sub on_unload {
    my ($mod, $event) = @_;
    foreach my $name ($mod->list_store_items('capabilities')) {
        disable_capability($mod, undef, $name, 1);
        $pool->delete_cap($mod->name, $name);
    }
    delete $pool->{client_batch_types}{$_}
        for $mod->list_store_items('client_batches');
    return 1;
}

$mod
