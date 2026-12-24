#!/bin/bash
# The program can't start a process itself, so it waits for one of ours.
sleep 5 &
exec "$1" $!
