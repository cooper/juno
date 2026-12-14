# Copyright (c) 2012-14, Mitchell Cooper
#
# @name:            "Reload"
# @package:         "M::Reload"
# @description:     "reload the entire IRCd in one command"
#
# @depends.bases+   'UserCommands', 'OperNotices'
# @depends.modules+ 'JELP::Base'
#
# @author.name:     "Mitchell Cooper"
# @author.website:  "https://github.com/cooper"
#
package M::Reload;

use warnings;
use strict;

use utils qw(notice gnotice);

our ($api, $mod, $me, $pool);

# RELOAD command.
our %user_commands = (RELOAD => {
    code   => \&cmd_reload,
    desc   => 'reload the entire IRCd',
    params => '-oper(reload) ...(opt)'
});

sub init {

    # allow RELOAD to work remotely.
    $mod->register_global_command(name => 'reload');

    # notices.
    $mod->register_oper_notice(
        name   => 'reload',
        format => '%s %s by %s'
    ) or return;
    $mod->register_oper_notice(
        name   => 'reload_signal',
        format => '%s %s by a HUP signal (./juno reload)'
    ) or return;

    return 1;
}

sub cmd_reload {
    my ($user, $event, @rest) = @_;
    my ($verbose, $debug_verbose);

    # the second arg might be verbosity flags
    if (length $rest[1]) {
        $verbose++                      if $rest[1] =~ m/v/;
        $verbose++, $debug_verbose++    if $rest[1] =~ m/d/;
    }

    # server parameter?
    if (my $server_mask_maybe = shift @rest) {
        my @servers = $pool->lookup_server_mask($server_mask_maybe);

        # no priv.
        if (!$user->has_flag('greload')) {
            $user->numeric(ERR_NOPRIVILEGES => 'greload');
            return;
        }

        # no matches.
        if (!@servers) {
            $user->numeric(ERR_NOSUCHSERVER => $server_mask_maybe);
            return;
        }

        # use forward_global_command() to send it out.
        my $matched = server::protocol::forward_global_command(
            \@servers,
            ircd_reload => $user, $rest[1], $server::protocol::INJECT_SERVERS
        ) if @servers;
        my %matched = $matched ? %$matched : ();

        # if $me is not in %done, we're not reloading locally.
        return 1 if !$matched{$me};

    }

    # Safe point - we're definitely going to reload locally
    my $prefix = $user->is_local ? '' : "[$$me{name}] ";
    my $info = reload_local(
        sub { $user->server_notice($prefix.shift) },
        $verbose, $debug_verbose
    );

    gnotice($user, reload => $me->name, $info, $user->notice_info);
    return 1;
}

# reload this server from a HUP signal, which ./juno reload sends.
# ircd::signalhup() calls this when etc/HUP says reload.
sub reload_by_signal {
    my $info = reload_local();
    gnotice(reload_signal => $me->name, $info);
    return 1;
}

# reload the entire IRCd on this server. $say, if given, is called with each
# line of the module summary ($verbose) and the reload log ($debug_verbose).
# returns a description of what happened, such as 'upgraded from 13.40 to 13.41'
sub reload_local {
    my ($say, $verbose, $debug_verbose) = @_;
    $say ||= sub { };
    my $old_v = $ircd::VERSION;

    # log to the caller if debug.
    my $cb;
    $cb = $api->on(log => sub { $say->("- $_[1]") },
        name      => 'cmd.reload',
        permanent => 1 # we will remove it manually afterward
    ) if $debug_verbose;

    # redefine Evented::Object before anything else.
    $ircd::disable_warnings++;
    {
        no warnings 'redefine';
        do $_ foreach grep { /^Evented\/Object/ } keys %INC;
    }
    $ircd::disable_warnings--;

    # store old state
    my $previous_state = ircd::change_start();

    # determine modules loaded beforehand.
    my @mods_loaded = @{ $api->{loaded} };
    my $num = scalar @mods_loaded;

    # put bases last.
    my $ircd = $api->get_module('ircd');
    my (@not_bases, @bases);
    foreach my $module (@mods_loaded) {

        # ignore ircd, unloaded modules, and submodules.
        next if $module == $ircd;
        next if $module->{UNLOADED};
        next if $module->{parent};

        my $is_base = $module->name =~ m/Base/;
        push @not_bases, $module if !$is_base;
        push @bases,     $module if  $is_base;
    }

    # reload ircd first, non-bases, then bases.
    #
    # 1. ircd       --  do the actual server upgrade
    # 2. non-bases  --  reload normal modules, allowing bases to react
    # 3. bases      --  reload bases, now that module.* events have been fired
    #
    $api->reload_module($ircd, @not_bases, @bases);
    my $new_v = ircd->VERSION;


    # module summary.
    $say->("- Module summary") if $verbose;
    my $reloaded = 0;
    foreach my $old_m (@mods_loaded) {
        my $new_m = $api->get_module($old_m->name);

        # not loaded.
        if (!$new_m) {
            $say->("    - NOT LOADED: $$old_m{name}{full}");
            next;
        }

        # version change.
        if ($new_m->{version} > $old_m->{version}) {
            $say->(
                "    - Upgraded: $$new_m{name}{full} ".
                "($$old_m{version} -> $$new_m{version})"
            ) if $verbose;
            next;
        }

        $reloaded++;
    }

    # find new modules.
    NEW: foreach my $new_m (@{ $api->{loaded} }) {
        foreach my $old_m (@mods_loaded) {
            next NEW if $old_m->name eq $new_m->name;
        }
        $say->("    - Loaded: $$new_m{name}{full}") if $verbose;
    }

    $say->("    - $reloaded modules reloaded and not upgraded") if $verbose;

    # difference in version.
    my $info;
    if ($new_v != $old_v) {
        my $amnt = sprintf('%.f', ($new_v - $::VERSION) * 100);
        my $direction = $new_v < $old_v ? 'downgraded' : 'upgraded';
        $info = "$direction from $old_v to $new_v (up $amnt versions since start)";
    }
    else {
        $info = 'reloaded';
    }

    # accept changes
    ircd::change_end($previous_state);

    $api->delete_callback('log', $cb->{name}) if $cb;
    return $info;
}

$mod
