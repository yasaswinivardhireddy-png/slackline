#!/usr/bin/env perl
# Groups the failures of a regression by cause.
#
#   triage.pl [--json] [--limit N] LOG_OR_DIRECTORY...
#
# A nightly run can fail in hundreds of tests because of one bug. Two failures belong to the same bucket when they have the
# same design and the same first message after times, values, seeds and paths are removed. Works on the logs of Slackline,
# UVM, Icarus Verilog, Verilator and SymbiYosys.
use strict;
use warnings;
use File::Basename qw(basename);
use File::Find qw(find);
use Getopt::Long qw(GetOptions);

my ($json, $limit) = (0, 20);
GetOptions('json' => \$json, 'limit=i' => \$limit) or die "usage: $0 [--json] [--limit N] LOG_OR_DIRECTORY...\n";
die "usage: $0 [--json] [--limit N] LOG_OR_DIRECTORY...\n" unless @ARGV;

# The first matching rule names the kind of failure. The order goes from the most to the least specific message.
my @rules = (
    [ 'mismatch',  qr/^MISMATCH\s+cycle=(?<time>\d+)\s+signal=(?<what>\w+)/ ],
    [ 'mismatch',  qr/UVM_ERROR.*\[MISMATCH\]\s+signal=(?<what>\w+)/ ],
    [ 'coverage',  qr/UVM_ERROR.*\[COVERAGE\]\s+(?<what>.+)/ ],
    [ 'fatal',     qr/UVM_FATAL\s.*?\[(?<what>\w+)\]/ ],
    [ 'uvm error', qr/UVM_ERROR\s.*?\[(?<what>\w+)\]/ ],
    [ 'assertion', qr/(?:Assert failed|failed assertion)\s+(?:in\s+)?(?<what>[\w.]+)/ ],
    [ 'compile',   qr/(?:syntax error|%Error[^:]*:|\berror:)\s*(?<what>.*)/ ],
    [ 'timeout',   qr/(?<what>timeout|did not finish|disappeared)/i ],
);

sub signature {
    my ($text) = @_;
    for ($text) {
        s{[\w./\\-]+[/\\]}{}g;                   # Directories
        s/\b0x[0-9a-f]+\b|\b\d+'[bdh][0-9a-f]+\b/#/gi;    # Values
        s/\b\d+(?:\.\d+)?\s*(?:ns|ps|us|s)?\b/#/g;        # Times and line numbers
        s/\s+/ /g;
        s/^\s+|\s+$//g;
    }
    return lc $text;
}

my @files;
find({ wanted => sub { push @files, $File::Find::name if -f && /\.log$/ }, no_chdir => 1 }, $_) for grep { -d } @ARGV;
push @files, grep { -f } @ARGV;

my (%buckets, $clean);
for my $file (sort @files) {
    open my $in, '<', $file or do { warn "$file: $!\n"; next };
    my ($design, $test) = basename($file, '.log') =~ /^([^.]+)\.?(.*)$/;
    my $hit;
  LINE: while (my $line = <$in>) {
        chomp $line;
        for my $rule (@rules) {
            my ($kind, $pattern) = @$rule;
            next unless $line =~ $pattern;
            my ($what, $time) = ($+{what}, $+{time});
            $hit = { kind => $kind, what => signature($what), time => $time, line => $line };
            last LINE;
        }
    }
    close $in;
    if (!$hit) { $clean++; next }
    my $bucket = $buckets{"$design\t$hit->{kind}\t$hit->{what}"} //=
        { design => $design, kind => $hit->{kind}, what => $hit->{what}, tests => [], example => $hit->{line}, file => $file };
    push @{ $bucket->{tests} }, $test || $design;
    # The earliest failure has the shortest waveform, so it is the one to debug.
    if (defined $hit->{time} && (!defined $bucket->{cycle} || $hit->{time} < $bucket->{cycle})) {
        @$bucket{qw(cycle example file)} = ($hit->{time}, $hit->{line}, $file);
    }
}

my @sorted = sort { @{ $b->{tests} } <=> @{ $a->{tests} } || $a->{design} cmp $b->{design} || $a->{what} cmp $b->{what} } values %buckets;
splice @sorted, $limit if @sorted > $limit;

if ($json) {
    my $quote = sub { my $s = shift // ''; $s =~ s/(["\\])/\\$1/g; $s =~ s/([\x00-\x1f])/sprintf '\\u%04x', ord $1/ge; qq("$s") };
    print '[', join(",\n ", map {
        my $b = $_;
        '{' . join(', ', (map { "\"$_\": " . $quote->($b->{$_}) } qw(design kind what example file)),
            '"count": ' . @{ $b->{tests} }, '"cycle": ' . ($b->{cycle} // 'null')) . '}'
    } @sorted), "]\n";
} else {
    my $failures = 0;
    $failures += @{ $_->{tests} } for values %buckets;
    printf "%d failing logs in %d buckets, %d logs without a known failure\n", $failures, scalar keys %buckets, $clean // 0;
    printf "%5s  %-12s %-10s %-28s %s\n", qw(count design kind signature debug) if @sorted;
    printf "%5d  %-12s %-10s %-28s %s%s\n", scalar @{ $_->{tests} }, @$_{qw(design kind)}, substr($_->{what}, 0, 28), basename($_->{file}),
        defined $_->{cycle} ? " (cycle $_->{cycle})" : '' for @sorted;
}
exit(%buckets ? 1 : 0);
