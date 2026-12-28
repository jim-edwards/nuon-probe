# N501 firmware

`extract.py` unpacks the firmware of a Samsung DVD-N501 into files.

```sh
python3 -I tools/n501-firmware/extract.py NUON.CD out/       # the update disc
python3 -I tools/n501-firmware/extract.py flash.bin out/     # a 2 MB flash image
```

It takes either of two inputs:
- `NUON.CD` from Samsung's firmware update disc.
- A 2 MB image of the player's flash, such as a read over the debug link or MAME's `.nic11`.

The script's docstring describes the layouts and the files it writes:
- the flash image;
- the boot code, HAL, Presentation Engine, player application and `ui.dat`, each COFF section inflated;
- the menu files;
- the menu images and the updater's screens, as PPM.

The firmware is Samsung's and VM Labs' code, so this repository holds only the tool. Its output stays out of it.
