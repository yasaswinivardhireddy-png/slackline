#!/usr/bin/env perl
# Tests for tools/triage.pl. Run with: prove tests/triage.t
use strict;
use warnings;
use File::Temp qw(tempdir);
use FindBin qw($Bin);
use Test::More;

my $tool = "$Bin/../tools/triage.pl";
my $dir  = tempdir(CLEANUP => 1);

sub logfile {
    my ($name, $text) = @_;
    open my $out, '>', "$dir/$name.log" or die $!;
    print $out $text;
    close $out;
}

sub triage {
    my $text = qx($^X $tool @_);
    return ($text, $? >> 8);
}

logfile('fifo.sim-1',  "MISMATCH cycle=82 signal=full expected=0 got=1\nRESULT fail cycles=83\n");
logfile('fifo.sim-2',  "MISMATCH cycle=40 signal=full expected=1 got=0\n");
logfile('fifo.sim-3',  "MISMATCH cycle=51 signal=dout expected=3a got=00\n");
logfile('alu.sim-1',   "MISMATCH cycle=9 signal=full expected=1 got=0\n");
logfile('uart.uvm',    "UVM_INFO ok\nUVM_ERROR /home/a/tb.sv(41) \@ 120: env.sb [MISMATCH] signal=tx expected=1 got=0\n");
logfile('dma.lint-1',  "/tmp/slk_1/rtl.sv:12: syntax error\n");
logfile('dma.lint-2',  "/tmp/slk_2/rtl.sv:977: syntax error\n");
logfile('tlb.sim-1',   "RESULT pass cycles=2000\n");

my ($text, $code) = triage($dir);
is $code, 1, 'failures give exit code 1';
like $text, qr/^7 failing logs in 5 buckets, 1 logs without a known failure/, 'counts failures and buckets';
like $text, qr/^\s+2\s+fifo\s+mismatch\s+full\s+fifo\.sim-2\.log \(cycle 40\)/m, 'same signal is one bucket, with the shortest run to debug';
like $text, qr/^\s+1\s+alu\s+mismatch\s+full/m, 'another design is another bucket';
like $text, qr/^\s+1\s+uart\s+mismatch\s+tx/m, 'UVM messages are understood';
like $text, qr/^\s+2\s+dma\s+compile/m, 'paths and line numbers do not split a bucket';

my ($json) = triage('--json', '--limit', 1, $dir);
like $json, qr/^\[\{"design": "dma".*"count": 2.*\}\]$/s, 'JSON output respects the limit';
unlike $json, qr/\n./, 'one bucket is one line';

mkdir "$dir/clean";
open my $out, '>', "$dir/clean/ok.log" or die $!;
print $out "RESULT pass\n";
close $out;
is((triage("$dir/clean"))[1], 0, 'no failure gives exit code 0');

done_testing;
