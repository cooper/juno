# Copyright (c) 2026, Mitchell Cooper
#
# JELP.pm
#
# @name:            'Account::JELP'
# @package:         'M::Account::JELP'
# @description:     'JELP account propagation'
#
# @author.name:     'Mitchell Cooper'
# @author.website:  'https://github.com/cooper'
#
# depends on JELP::Base, but don't put that here.
# companion submodule loading takes care of it.
#
# This keeps every server's copy of the accounts in sync, the way Ban::JELP
# does for bans:
#
#   ACCT        burst: the name, modified and added time of every record
#   ACCTIDK     "send me these": the names wanted after ACCT
#   ACCTINFO    one whole record, sent on every change and in answer to ACCTIDK
#   ACCTDEL     a deletion, sent when it happens and in the burst
#
# Which record wins is up to M::Account::merge_record and merge_delete.
# Nothing is sent or taken over a link without TLS, unless its connect block
# has unsafe_plaintext_accounts (M::Account::may_sync).
#
package M::Account::JELP;

use warnings;
use strict;
use 5.010;

use utils qw(notice);

our ($api, $mod, $pool, $conf, $me);

*jelp_message = *M::JELP::Base::jelp_message;

# longest list of names sent on one line
my $line_max = 400;

our %jelp_outgoing_commands = (
    acct     => \&out_acct,
    acctidk  => \&out_acctidk,
    acctinfo => \&out_acctinfo,
    acctdel  => \&out_acctdel
);

# relay says how a server without Account passes these on (see FWD in
# jelp.md): the burst exchange goes to one server, the rest to every server.
# all of them are sensitive, so a relaying server applies the TLS rule too.
our %jelp_incoming_commands = (
    ACCT => {
                   # :sid ACCT        name,modified,added ...
        params    => '-source(server) ...',
        code      => \&in_acct,
        relay     => 'target',
        sensitive => 1
    },
    ACCTIDK => {
                   # :sid ACCTIDK     name ...
        params    => '-source(server) ...',
        code      => \&in_acctidk,
        relay     => 'target',
        sensitive => 1
    },
    ACCTINFO => {
                   # @hash=...;... :sid ACCTINFO name
        params    => '-source(server) *',
        code      => \&in_acctinfo,
        relay     => 'broadcast',
        sensitive => 1
    },
    ACCTDEL => {
                   # @by=... :sid ACCTDEL name deleted
        params    => '-source(server) * *',
        code      => \&in_acctdel,
        relay     => 'broadcast',
        sensitive => 1
    }
);

# the burst exchange can run with a server reached only through servers
# without Account, as long as they relay.
our %jelp_far_bursts = (ACCT => \&burst_accounts);

*send_to = *M::JELP::Base::send_to;

sub init {
    $pool->on('server.send_jelp_burst' => \&burst_accounts,
        name    => 'jelp.accountburst',
        after   => 'jelp.mainburst',
        with_eo => 1
    );
    return 1;
}

# with a server linked here, or one further away (%jelp_far_bursts). for one
# further away, the servers in between check the links after this one.
sub burst_accounts {
    my ($server, $fire, $time) = @_;
    return 1 if $server->{accounts_negotiated}++;

    # this link can't carry accounts.
    my $link = $server->location;
    if (!M::Account::may_sync($link)) {
        notice(account_no_sync => $link->notice_info);
        return 1;
    }

    my @recs = grep defined, map M::Account::get_record($_),
        M::Account::record_names();
    send_to($server, acct => @recs) if @recs;
    send_to($server, acctdel => @$_) foreach M::Account::all_deleted();
    return 1;
}

# split words into lines of at most $line_max bytes.
sub lines_of {
    my ($prefix, @words) = @_;
    my (@lines, $line);
    foreach my $word (@words) {
        if (defined $line && length($line) + length($word) + 1 > $line_max) {
            push @lines, $line;
            undef $line;
        }
        $line = defined $line ? "$line $word" : "$prefix $word";
    }
    push @lines, $line if defined $line;
    return @lines;
}

# Outgoing
# -----

# ACCT: burst records
sub out_acct {
    my $to_server = shift;
    return if !@_ || !M::Account::may_sync($to_server);
    return lines_of(":$$me{sid} ACCT",
        map { join ',', @$_{qw(account modified added)} } @_);
}

# ACCTIDK: request records
sub out_acctidk {
    my $to_server = shift;
    return if !@_ || !M::Account::may_sync($to_server);
    return lines_of(":$$me{sid} ACCTIDK", @_);
}

# ACCTINFO: a whole record
sub out_acctinfo {
    my ($to_server, $rec) = @_;
    return if !M::Account::may_sync($to_server);
    my %tags = map { $_ => $rec->{$_} }
        grep { defined $rec->{$_} } qw(
            hash email added changed ip modified origin by setup setup_expires
        );
    $tags{certfps} = join ',', map { "$$_[0]:$$_[1]" } @{ $rec->{certfps} }
        if @{ $rec->{certfps} || [] };
    return jelp_message(
        command => 'ACCTINFO',
        source  => $me,
        params  => [ $rec->{account} ],
        tags    => \%tags
    )->data;
}

# ACCTDEL: a deletion
sub out_acctdel {
    my ($to_server, $act_name, $when, $by) = @_;
    return if !M::Account::may_sync($to_server);
    return jelp_message(
        command => 'ACCTDEL',
        source  => $me,
        params  => [ $act_name, $when ],
        tags    => { defined $by ? (by => $by) : () }
    )->data;
}

# Incoming
# -----

# ACCT: burst records. ask for those we don't have, those which changed
# since ours, and other registrations of names we have.
sub in_acct {
    my ($server, $msg, $source_serv, @items) = @_;
    return if !M::Account::may_sync($server);
    my @idk;
    foreach my $item (@items) {
        my ($name, $modified, $added) = split /,/, $item;
        next if !length $name || !length $modified;
        $name = lc $name;
        my $when = M::Account::deleted_at($name);
        next if defined $when && $when >= $modified;
        my $rec = M::Account::get_record($name);
        next if $rec && $rec->{added} == ($added // 0) &&
            $rec->{modified} >= $modified;
        push @idk, $name;
    }

    # the server which sent it may be further away.
    send_to($source_serv, acctidk => @idk) if @idk;
    return 1;
}

# ACCTIDK: send the records asked for. they go to the server this came
# through, which passes them on like any other ACCTINFO, so they reach the
# server which asked even if it's further away.
sub in_acctidk {
    my ($server, $msg, $source_serv, @names) = @_;
    return if !M::Account::may_sync($server);
    foreach my $name (@names) {
        my $rec = M::Account::get_record($name) or next;
        $server->forward(acctinfo => $rec);
    }
    return 1;
}

# ACCTINFO: a whole record
sub in_acctinfo {
    my ($server, $msg, $source_serv, $act_name) = @_;
    return if !M::Account::may_sync($server);
    return if !M::Account::valid_account($act_name);

    my %rec = (account => lc $act_name);
    foreach my $key (qw(
        hash email added changed ip modified origin by setup setup_expires
    )) {
        my $value = $msg->tag($key);
        $rec{$key} = $value if defined $value && length $value;
    }
    return if !defined $rec{added} || !defined $rec{modified};
    $rec{certfps} = [
        grep { $_->[0] =~ m/^[0-9a-f]{40,128}$/ }
        map  { [ split /:/, $_, 2 ] }
        split /,/, $msg->tag('certfps') // ''
    ];

    # take it, and pass it on if we did.
    M::Account::merge_record(\%rec) or return 1;
    $msg->broadcast(acctinfo => M::Account::get_record($rec{account}));
    return 1;
}

# ACCTDEL: a deletion
sub in_acctdel {
    my ($server, $msg, $source_serv, $act_name, $when) = @_;
    return if !M::Account::may_sync($server);
    return if !M::Account::valid_account($act_name) || $when !~ m/^\d+$/;
    my $by = $msg->tag('by') // $source_serv->name;
    M::Account::merge_delete($act_name, $when, $by) or return 1;
    $msg->broadcast(acctdel => lc $act_name, $when, $by);
    return 1;
}

$mod
