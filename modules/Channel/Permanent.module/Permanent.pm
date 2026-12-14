# Copyright (c) 2016, Mitchell Cooper
#
# @name:            'Channel::Permanent'
# @package:         'M::Channel::Permanent'
# @description:     'adds permanent channel support'
#
# @depends.bases+   'ChannelModes'
#
# @author.name:     'Mitchell Cooper'
# @author.website:  'https://github.com/cooper'
#
package M::Channel::Permanent;

use warnings;
use strict;
use 5.010;

use modes;
use Evented::Database qw(edb_encode edb_decode);

our ($api, $mod, $pool, $conf, $me);

our (
    $table,         # Evented::Database permanent channels table
    $restoring      # true while channels are being restored
);

our %channel_modes = (
    permanent => { code => \&cmode_permanent }
);

# Evented::Database permanent channels table format
my @format = (
    id          => 'TEXT',      # channel ID (lowercased name)
    name        => 'TEXT',      # channel name
    time        => 'INTEGER',   # channel TS
    modes       => 'TEXT',      # encoded [ name, param, setby, time ] list
    topic       => 'TEXT',      # topic text
    topic_setby => 'TEXT',      # topic setter
    topic_time  => 'INTEGER'    # topicTS
);

sub init {

    # create or update the table.
    $table = $conf->table('permanent_channels')             or return;
    $table->create_or_alter(@format);

    $pool->on('channel.can_destroy' => \&on_can_destroy, 'channel.permanent');

    # keep the stored copy up-to-date.
    $pool->on("channel.$_" => \&on_change, 'channel.permanent.store')
        for qw(modes_changed topic_changed time_changed);

    # bring back the stored channels. during boot, wait until the other
    # modules have loaded so that the modes they provide are known.
    if ($::has_booted) {
        restore_channels();
    }
    else {
        $::loop->later(\&restore_channels);
    }

    return 1;
}

# prevent non-opers from (un)setting the mode
sub cmode_permanent {
    my ($channel, $mode) = @_;
    $mode->{has_basic_status} or return;

    # if not force, user must have set_permanent
    my $user = $mode->{source};
    undef $user if !$user || !$user->isa('user');
    if (!$mode->{force} && $user && !$user->has_flag('set_permanent')) {
        return;
    }

    return 1;
}

# stop channel destruction if permanent
sub on_can_destroy {
    my ($channel, $event) = @_;
    $event->stop('permanent') if $channel->is_mode('permanent');
}

# a channel's modes, topic, or time changed
sub on_change {
    my ($channel, $event, $changes) = @_;
    return if $restoring;

    # it's permanent, so store it
    return store_channel($channel) if $channel->is_mode('permanent');

    # it just stopped being permanent
    return forget_channel($channel)
        if $changes && grep { $_->[1] eq 'permanent' } $changes->stated;
}

###############
### STORAGE ###
################################################################################

# store a channel in the database
sub store_channel {
    my $channel = shift;
    my $topic = $channel->topic || {};
    $table->row(id => $channel->id)->insert_or_update(
        name        => $channel->name,
        time        => $channel->{time},
        modes       => edb_encode(channel_modes($channel)),
        topic       => $topic->{topic},
        topic_setby => $topic->{setby},
        topic_time  => $topic->{time}
    );
}

# remove a channel from the database
sub forget_channel {
    my $channel = shift;
    $table->row(id => $channel->id)->delete;
}

# all modes but status modes, by name, with string parameters.
# list modes keep who set each entry and when.
sub channel_modes {
    my $channel = shift;
    my @modes;
    foreach my $name (sort keys %{ $channel->{modes} }) {
        my $type = $me->cmode_type($name);
        next if $type == MODE_UNKNOWN || $type == MODE_STATUS;

        # list modes; one for each entry
        if ($type == MODE_LIST) {
            push @modes, [
                $name, _stringify($name, $_->[0]),
                $_->[1]{setby}, $_->[1]{time}
            ] for $channel->list_elements($name, 1);
            next;
        }

        my $param = $channel->mode_parameter($name);
        push @modes, [ $name, _stringify($name, $param) ];
    }
    return \@modes;
}

# the parameter as a client would have sent it
sub _stringify {
    my ($name, $param) = @_;
    return $param if !defined $param;
    return modes::_stringify_cmode_parameter($me, $name, $param, 1);
}

# recreate the stored channels which do not exist
sub restore_channels {
    local $restoring = 1;
    foreach my $row ($table->rows->select_hash) {
        next if $pool->lookup_channel($row->{name});
        my $channel = $pool->new_channel(
            name => $row->{name},
            time => $row->{time}
        ) or next;

        # modes. these go through the mode blocks just as they would from a
        # user, so a mode whose module is not loaded is skipped.
        my $stored = edb_decode($row->{modes}) || [];
        my $modes = modes->new;
        $modes->push_mode($_->[0] => $_->[1]) for @$stored;
        $channel->handle_modes($me, $modes, 1);

        # restore who set each list entry and when
        foreach (@$stored) {
            my ($name, $param, $setby, $time) = @$_;
            next if !defined $setby;
            my ($entry) = grep { $_->[0] eq $param }
                $channel->list_elements($name, 1);
            @{ $entry->[1] }{'setby', 'time'} = ($setby, $time) if $entry;
        }

        # topic
        $channel->{topic} = {
            topic  => $row->{topic},
            setby  => $row->{topic_setby},
            time   => $row->{topic_time},
            source => $me->id
        } if length $row->{topic};

        L("restored permanent channel $$channel{name}");
    }
}

$mod
