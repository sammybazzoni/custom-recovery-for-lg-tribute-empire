# EXPERIMENT: LineageOS 24.0 recovery for mcv1s

This branch tries to build the newest LineageOS recovery. It may not build, and
even if it builds it may not boot: the phone has a 3.18 kernel. The 15.1
recovery is on the `lineageos` branch; TWRP is on `main`.

`skip-paths.txt` lists the source left out to fit a GitHub runner. The source is
downloaded in batches, deleting each batch's Git data to save disk space.
Do not flash any result before it has been checked.

## Battery (run on your PC after building)
The battery program comes from your own stock recovery, so it is not in this
repository. Add it to the downloaded image (needs `sudo apt install lz4`):

    python3 add_battery.py recovery.bin lineage-recovery-mcv1s-UNTESTED.img lineage-battery.img

In the recovery, do not use factory reset, wipe or format, and do not flash or
erase anything through fastboot.
