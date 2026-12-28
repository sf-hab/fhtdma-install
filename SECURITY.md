# Security policy

## Reporting a problem

Please report security problems privately, not in a public issue: on this repository's
**Security** tab, choose **Report a vulnerability** (GitHub's private reporting). Only the
maintainers see the report. You should hear back within two weeks.

## What counts

FH-TDMA LoRa has **no encryption and no authentication by design**: anyone with the firmware
and a net call can join or listen to that net, and the Pi-to-Pi link trusts its peers. That
is known and not a vulnerability. Problems worth reporting include:

- the utility flashing firmware that doesn't match its SHA-256 manifest;
- a release download that isn't what the release workflow built;
- anything that lets a file, board or network reply run code on the PC.

## Supported versions

Only the newest version is supported: `main` of each repository, and the newest
[setup utility release](https://github.com/sf-hab/fhtdma-install/releases). Fixes are not
backported.
