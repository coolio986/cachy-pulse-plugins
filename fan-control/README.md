# Fan control

Sets the speed of each fan header, fixed or by CPU temperature, from a page in Cachy Pulse. A cooler's pump is on one of the headers too. For MSI boards with a Nuvoton NCT6687D, such as the MAG X670E TOMAHAWK WIFI.

![Fan control page](../docs/fan-control.png)

## Set up

In Cachy Pulse, open **Settings** at the bottom left, then **Plugins**. Install **Fan control**, restart Cachy Pulse when asked, then choose **Set up**. By hand, from this folder: `sudo sh install.sh`, and `sudo sh install.sh remove` to undo it.

Setup uses the `nct6687` driver if one is installed, for example the AUR package `nct6687d-dkms-git`. Otherwise it builds the copy in `driver/` with DKMS, which rebuilds it after kernel updates. That needs `dkms` and your kernel's headers. The kernel's own `nct6683` driver can only read this chip, so it is blacklisted. The service needs `python3`.

The service then starts with the PC. Headers that you do not touch stay with the BIOS. If you used the Pump plugin of Cachy Pulse 1.1, setup replaces it and keeps its settings. Remove the plugin before you uninstall Cachy Pulse, because the service keeps running without it.

## Command line

```sh
cachy-fan-control                                show every header
cachy-fan-control 2 fixed 70
cachy-fan-control 2 curve 40:60 60:80 75:100
cachy-fan-control 2 auto                         give it back to the BIOS
```

Set a header to PWM, not DC, in the BIOS if a pump is on it. An all-in-one cooler with a single cable, such as the ARCTIC Liquid Freezer II, gets its pump and fans changed together.

## Safety

- A controlled header never goes below 30 %.
- It goes to 100 % from 92 °C until the CPU is below 85 °C, when the temperature cannot be read, or when its fan was turning and then reports 0 RPM.
- If the service stops or crashes, the BIOS takes over: at once on a normal stop, within 15 seconds otherwise.
- Only root and the user who set it up can give the service orders. The service has no network access.

`python3 test.py` tests the service on a simulated board.
