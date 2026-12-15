# Copyright (c) 2016, Mitchell Cooper
#
# Created on Mitchells-MacBook-Pro.local
# Sun Feb 15 23:50:52 EST 2015
# Set.pm
#
# @name:            'Configuration::Set'
# @package:         'M::Configuration::Set'
# @description:     'set and fetch configuration values across servers'
#
# @author.name:     'Mitchell Cooper'
# @author.website:  'https://github.com/cooper'
#
# @depends.bases+   'UserCommands'
# @depends.modules+ 'JELP::Base'
#
package M::Configuration::Set;

use warnings;
use strict;
use 5.010;

use utils qw(conf);
use Evented::Database qw(edb_encode edb_decode);
use Scalar::Util qw(blessed);
use Cwd qw(abs_path);
use File::Basename qw(dirname basename);
use Fcntl qw(O_WRONLY O_CREAT O_EXCL);

our ($api, $mod, $pool, $me, $conf);

our %jelp_outgoing_commands = (
    confget => \&out_confget,
    confset => \&out_confset
);

our %user_commands = (
    CONFSET => {
        code    => \&cmd_confset,
        desc    => 'set a configuration value',
        params  => '-oper(confset) *           *        :'
                  #                server_mask location value
    },
    CONFDEL => {
        code    => \&cmd_confdel,
        desc    => 'delete a configuration value',
        params  => '-oper(confset) *           *'
                  #                server_mask location
    },
    CONFGET => {
        code    => \&cmd_confget,
        desc    => 'get a configuration value',
        params  => '-oper(confget) *           *'
                  #                server_mask location
    }
);

my @help_text = (
    'Incorrect value syntax. Please refer to these examples:',
    '| ----------- | ------------ | --------- |',
    '| Number      | String       | Boolean   |',
    '| 3.14        | "some text"  | on/off    |',
    '| ----------- | ------------ | --------- |',
    '| List        | Map          | Null      |',
    '| [ 1, "hi" ] | { "a": "b" } | undef     |',
    '| ----------- | ------------ | --------- |'
);

sub init {
    $mod->register_global_command(name => $_) || return
        foreach qw(confset confget);
    return 1;
}

sub forwarder {
    my ($command, $user, $server_mask_maybe, $gflag, @cmd_args) = @_;

    # if no dot in server, it's not a server.
    # it's the first argument. use the local server.
    # this might cause problems for CONFSET because of :
    my @servers;
    if ($server_mask_maybe =~ m/[\.\*\$]/) {
        @servers = $pool->lookup_server_mask($server_mask_maybe);
    }
    else {
        @servers = $me;
        unshift @cmd_args, $server_mask_maybe;
    }

    # no priv.
    if (!$user->has_flag($gflag)) {
        $user->numeric(ERR_NOPRIVILEGES => $gflag);
        return 1;
    }

    # no matches.
    if (!@servers) {
        $user->numeric(ERR_NOSUCHSERVER => $server_mask_maybe);
        return 1;
    }

    # wow there are matches.
    my %done;
    foreach my $serv (@servers) {

        # already did this one!
        next if $done{$serv};
        $done{$serv} = 1;

        # if it's $me, skip.
        # if there is no connection (whether direct or not),
        # uh, I don't know what to do at this point!
        next if $serv->is_local;
        next unless $serv->location;

        # pass it on :)
        $serv->forward(lc $command => $user, $serv, @cmd_args);

    }

    # if $me is done, just keep going.
    return !$done{$me};

}

sub cmd_confget {
    my ($user, $event, $server_mask, $location) = @_;

    # if not for me, forward
    forwarder(
        'CONFGET',
        $user, $server_mask, 'gconfget', $location
    ) and return 1;

    my $serv_name = $user->is_local ? '' : " <$$me{name}>";

    # find location
    $location  //= $server_mask;
    my ($block, $key) = parse_location($location);
    if (!$block) {
        $user->server_notice(confget =>
            "Invalid location '$location'$serv_name");
        return;
    }

    # use all keys of the key is '*'
    my @locations = [ $block, $key ];
    if ($key eq '*') {
        my @keys = $conf->keys_of_block($block);
        @locations = map [ $block, $_ ], @keys;
    }

    # no keys were found
    if (!@locations) {
        $user->server_notice(confget => "Nothing matches$serv_name");
        return;
    }

    # send each result
    foreach (@locations) {
        my @location = @$_;
        my $pretty   = pretty_location(@location);

        # get the value
        my ($ok, $value_str) = pretty_value($conf->_get(1, @location));
        if (!$ok) {
            chomp $value_str;
            $user->server_notice(confget => $value_str);
            return;
        }

        $user->server_notice(confget => "$pretty = $value_str$serv_name");
    }
}

sub cmd_confset {
    my ($user, $event, $server_mask, $location, $value_str) = @_;

    # if not for me, forward
    forwarder(
        'CONFSET',
        $user, $server_mask, 'gconfset', $location,
        ":$value_str"
    ) and return 1;


    # find location
    $location  //= $server_mask;
    my @location = parse_location($location);
    if (!@location) {
        $user->server_notice(confget => "Invalid location '$location'");
        return;
    }

    # handle input
    my ($ok, $value) = parse_value($value_str);
    if (!$ok) {
        chomp $value;
        $user->server_notice(confset => $_) for (
            $value,
            @help_text
        );
        return;
    }

    # store
    my $pretty = pretty_location(@location);
    $value_str = pretty_value($value);
    $conf->store(@location, $value);

    my $serv_name = $user->is_local ? '' : " <$$me{name}>";

    # keep the configuration file in sync, if enabled
    my $saved = '';
    if (file_sync_enabled()) {
        my ($ok, $err) = write_to_file(@location, $value);
        if ($ok) {
            $saved = ' (saved to '.basename($conf->{conffile}).')';
            L("$$user{nick} set $pretty in $$conf{conffile}");
        }
        else {
            L("Failed to set $pretty in $$conf{conffile}: $err");
            $user->server_notice(confset =>
                "$pretty was not saved to the configuration file: ".
                "$err$serv_name");
        }
    }

    $user->server_notice(confset => "Set $pretty = $value_str$saved$serv_name");
}

sub cmd_confdel {
    my ($user, $event, $server_mask, $location) = @_;
    cmd_confset($user, $event, $server_mask, $location, 'undef');
}

# block_type/key            -> (block_type, key)
# block_type/block_name/key -> ([block_type, block_name], key)
sub parse_location {
    my ($block_type, $block_name, $key) = split /\//, shift, 3;
    return unless length $block_name;
    return length $key ?
        ([ $block_type, $block_name ], $key)
    : ($block_type, $block_name);
}

sub pretty_location {
    my ($a, $b) = @_;
    return ref $a eq 'ARRAY' ? "[ $$a[0]: $$a[1] ] $b" : "[ $a ] $b";
}

sub parse_value {
    my $str = shift;

    # convert EDB undef/on/off
    return (1, undef) if $str eq 'undef';
    return (1, Evented::Configuration::on)  if $str eq 'on';
    return (1, Evented::Configuration::off) if $str eq 'off';

    my $decoded = edb_decode($str);
    return (!$@, $@ || $decoded);
}

sub pretty_value {
    my $value = edb_encode(shift);
    return (undef, $@) if $@;
    $value = "\2undef\2" if $value eq 'null';
    $value = "\2on\2"    if $value eq 'true';
    $value = "\2off\2"   if $value eq 'false';
    return (1, $value);
}

##########################
### CONFIGURATION FILE ###
##########################

# CONFSET changes go to the database. with [ confset ] write_file = on, they
# are also written to the configuration file. that option is read from the
# files only, never the database, so it can't be turned on from IRC:
# $conf is an Evented::Database, whose get() checks the database first, so
# this calls the Evented::Configuration get() it overrides instead.
sub file_sync_enabled {
    return $conf->Evented::Configuration::get('confset', 'write_file');
}

# write a value to the configuration file, or remove it if undef.
# returns true on success, or (undef, reason).
#
# the file is parsed with eval, so values are only ever written as literals
# built by perl_value(), and locations are checked so they can't add lines or
# blocks of their own. the new file is parsed before it replaces the old one,
# and it has to give the same value the database has.
#
sub write_to_file {
    my ($block, $key, $value) = @_;
    my ($b_type, $b_name) = ref $block ? @$block : ('section', $block);

    # check the location
    return (undef, 'include blocks are not written')
        if $b_type eq 'include';
    return (undef, "invalid block type '$b_type'")
        if $b_type !~ m/^[A-Za-z0-9_]+\z/;
    my $name_re = $b_type eq 'section' ? qr/[^\[\]#:\x00-\x1f\x7f]/
                                       : qr/[^\[\]#\x00-\x1f\x7f]/;
    return (undef, "invalid block name '$b_name'")
        if $b_name !~ m/^(?!\s)$name_re*(?<!\s)\z/ || !length $b_name;
    return (undef, "invalid key '$key'")
        if $key !~ m/^[A-Za-z0-9_]+(?:::[A-Za-z0-9_]+)*\z/;

    # the value as it will appear in the file
    my $literal;
    if (defined $value) {
        $literal = perl_value($value);
        return (undef, 'the value cannot be written to the file')
            if !defined $literal;
    }

    # read the file. if it's a symlink, the target is what gets updated
    my $file = abs_path($conf->{conffile});
    return (undef, "cannot find $$conf{conffile}") if !defined $file;
    open my $fh, '<', $file or return (undef, "cannot read $file: $!");
    my $old = do { local $/; <$fh> } // '';
    close $fh;

    # make the change and tidy up
    my @lines = split /\r?\n/, $old, -1;
    pop @lines if @lines && !length $lines[-1];
    update_lines(\@lines, $b_type, $b_name, $key, $literal);
    my $new = join "\n", tidy_lines(@lines), '';
    return 1 if $new eq $old;

    # write the new file beside the old one. O_EXCL so that nothing already
    # there (like a symlink) is written through
    my $tmp = dirname($file).'/.'.basename($file).".confset.$$";
    unlink $tmp;
    sysopen my $out, $tmp, O_WRONLY | O_CREAT | O_EXCL, 0600
        or return (undef, "cannot write $tmp: $!");
    my $fail = sub { unlink $tmp; return (undef, shift) };
    print $out $new;
    close $out              or return $fail->("cannot write $tmp: $!");
    chmod +(stat $file)[2] & 07777, $tmp;

    # make sure it parses and gives the value in the database
    my $check = Evented::Configuration->new(conffile => $tmp);
    my ($ok, $err) = $check->parse_config;
    return $fail->("the new file does not parse: $err") if !$ok;
    my $got = perl_value($check->_get(1, [ $b_type, $b_name ], $key));
    my $want = $literal // 'undef';
    if (!defined $got || $got ne $want) {
        $got //= '?';
        return $fail->(
            "the new file would give $got instead of $want ".
            "(is it set in an included file?)"
        );
    }

    rename $tmp, $file or return $fail->("cannot replace $file: $!");
    return 1;
}

# update, add or remove (if $literal is undef) a key in the lines of a file.
sub update_lines {
    my ($lines, $b_type, $b_name, $key, $literal) = @_;
    my ($in_block, $last_header, @key_lines);

    # find the key and the block, the same way the parser does
    my ($type, $name);
    for my $i (0..$#$lines) {
        (my $code = $lines->[$i]) =~ s/^\s*//;
        $code =~ s/\s*(#.*)$//;
        next unless length $code;

        # block header
        my $header;
        if ($code =~ m/^\[(.+?):(.+)\]$/) {
            ($type, $name) = (trim($1), trim($2));
            $header++;
        }
        elsif ($code =~ m/^\[(.+)\]$/) {
            ($type, $name) = ('section', trim($1));
            $header++;
        }
        if ($header) {
            $in_block = $type eq $b_type && $name eq $b_name;
            $last_header = $i if $in_block;
            next;
        }

        # key in this block
        next unless $in_block;
        my ($k) = $code =~ m/^([\w:]+)$/ ? $1 :
                  $code =~ m/^([\w:]+)\s*[:=]+(.+)$/ ? $1 : undef;
        push @key_lines, $i if defined $k && trim($k) eq $key;
    }

    # the key is already there. change every occurrence of it, or remove
    # them all if the value is undef
    if (@key_lines) {
        if (!defined $literal) {
            splice @$lines, $_, 1 for reverse @key_lines;
            return;
        }
        $lines->[$_] = replace_value($lines->[$_], $literal) for @key_lines;
        return;
    }

    # nothing to remove
    return if !defined $literal;

    # the block isn't there. add it to the end
    if (!defined $last_header) {
        push @$lines, '' if @$lines && $lines->[-1] =~ m/\S/;
        push @$lines, $b_type eq 'section' ?
            "[ $b_name ]" : "[ $b_type: $b_name ]";
        push @$lines, '', "    $key = $literal";
        return;
    }

    # add it after the last thing in the block, leaving out any blank lines
    # and unindented comments at the end, which belong to whatever's next
    my $end = $last_header + 1;
    $end++ while $end < @$lines && !is_header($lines->[$end]);
    my $after = $end - 1;
    $after-- while $after > $last_header &&
        $lines->[$after] =~ m/^(?:\s*|#.*)$/;

    # format it like the last key in the block
    my ($like) = grep { $lines->[$_] =~ m/^\s*[\w:]/ }
        reverse $last_header + 1 .. $after;
    my ($indent) = defined $like ? $lines->[$like] =~ m/^(\s*)/ : '    ';

    # if it's commented out in the block (like '#Eval' in [ api ]),
    # uncomment it, keeping its comment where it was
    my ($commented) = grep {
        $lines->[$_] =~ m/^\s+#\s*\Q$key\E(?=\s*(?:[:=]|#|$))/
    } reverse $last_header + 1 .. $after;
    if (defined $commented) {
        my $old = $lines->[$commented];
        my ($rest) = $old =~ m/^\s+#\s*(.*)$/;
        my ($code, $comment) = "$indent$rest" =~ m/^([^#]*?)\s*(#.*)?$/;
        my $line = $code;
        if (defined $comment) {
            my $col = index $old, '#', index($old, '#') + 1;
            $line = length $code < $col ?
                sprintf('%-*s%s', $col, $code, $comment) : "$code $comment";
        }
        $lines->[$commented] = replace_value($line, $literal);
        return;
    }

    my $line = "    $key = $literal";
    if (defined $like) {
        my ($before) = $lines->[$like] =~ m/^(\s*[\w:]+\s*)[:=]/;
        my $bare = $lines->[$like] =~ m/^\s*[\w:]+\s*(#.*)?$/;
        $line = $bare && $literal eq 'on' ? "$indent$key"
              : defined $before && length $before > length "$indent$key"
              ? sprintf("%-*s= %s", length $before, "$indent$key", $literal)
              : "$indent$key = $literal";
    }
    splice @$lines, $after + 1, 0, $line;
}

# replace the value on a line, keeping its key, spacing, and comment.
sub replace_value {
    my ($line, $literal) = @_;
    my ($code, $comment) = $line =~ m/^([^#]*?)\s*(#.*)?$/;
    my ($key_part, $sep) = $code =~ m/^(\s*[\w:]+)(\s*[:=]+\s*)?/;

    # a bare key is already on
    return $line if !defined $sep && $literal eq 'on';
    $sep //= ' = ';

    my $new = "$key_part$sep$literal";
    return $new if !defined $comment;

    # keep the comment where it was if there's room
    my $col = index $line, '#';
    return length $new < $col ?
        sprintf('%-*s%s', $col, $new, $comment) : "$new $comment";
}

# strip trailing whitespace, allow at most two blank lines in a row, and
# remove blank lines at the end.
sub tidy_lines {
    my @tidy;
    my $blank = 0;
    for (@_) {
        (my $line = $_) =~ s/\s+$//;
        $blank = length $line ? 0 : $blank + 1;
        push @tidy, $line if $blank <= 2;
    }
    pop @tidy while @tidy && !length $tidy[-1];
    return @tidy;
}

sub is_header {
    my $code = shift;
    $code =~ s/^\s*//;
    $code =~ s/\s*(#.*)$//;
    return $code =~ m/^\[.+\]$/;
}

sub trim { Evented::Configuration::trim(@_) }

# a value as a Perl literal for the configuration file. strings that aren't
# plain are double-quoted with everything but safe characters escaped, so
# nothing in them can interpolate or start a comment. returns undef for
# anything that can't be written.
sub perl_value {
    my $value = shift;
    return 'undef' if !defined $value;

    # booleans
    if (blessed $value) {
        return if !$value->isa('Evented::Configuration::Boolean') &&
                  !$value->isa('JSON::PP::Boolean')               &&
                  !$value->isa('JSON::XS::Boolean')               &&
                  !$value->isa('Types::Serialiser::Boolean');
        return $$value ? 'on' : 'off';
    }

    # lists
    if (ref $value eq 'ARRAY') {
        my @items;
        for (@$value) {
            my $item = perl_value($_);
            return if !defined $item;
            push @items, $item;
        }
        return @items ? '[ '.join(', ', @items).' ]' : '[]';
    }

    # maps
    if (ref $value eq 'HASH') {
        my @pairs;
        for (sort keys %$value) {
            my $item = perl_value($value->{$_});
            return if !defined $item;
            my $k = m/^[A-Za-z_][A-Za-z0-9_]*\z/ ? $_ : perl_string($_);
            push @pairs, "$k => $item";
        }
        return @pairs ? '{ '.join(', ', @pairs).' }' : '{}';
    }

    return if ref $value;

    # numbers
    return $value
        if $value =~ m/^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?\z/;

    return perl_string($value);
}

sub perl_string {
    my $str = shift;
    return "'$str'" if $str =~ m/^[\x20-\x7e]*\z/ && $str !~ m/['\\#]/;
    $str =~ s{([^A-Za-z0-9_ .,:;!?+*/=<>()~^%&|'\[\]\{\}-])}
             {sprintf '\x{%x}', ord $1}ge;
    return qq{"$str"};
}

sub out_confget {
    my ($to_server, $user, $serv, @cmd_args) = @_;
    ":$$user{uid} CONFGET \$$$serv{sid} @cmd_args"
}

sub out_confset {
    my ($to_server, $user, $serv, @cmd_args) = @_;
    ":$$user{uid} CONFSET \$$$serv{sid} @cmd_args"
}

$mod
