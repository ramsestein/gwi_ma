# Preparing the Windows PC

This PC captures protocols (for example, BIS ⇄ VitalRecorder), analyses them
with the tools in this repository and runs the bridge prototype. It can be the
research PC itself ([research PC](https://github.com/ramsestein/interfaz_bis_medtronic_raspi/blob/main/docs/research_pc.md)). The commands are for
PowerShell.

## 1. Python and git

1. Download 64-bit Python 3.12 or 3.13 from python.org and install it. On the
   first screen, tick **"Add python.exe to PATH"**.
2. Download and install Git for Windows from git-scm.com, with the default options.
3. Check in a new PowerShell:

```powershell
py --version
git --version
```

## 2. The repository and its dependencies

```powershell
cd ~
git clone https://github.com/ramsestein/gwi_ma.git
cd gwi_ma
py -m pip install -r requirements.txt vitaldb
```

All tool commands are run from the `gwi_ma` folder, with
`py -m src.<layer>.<tool>`. To update the code later, use `git pull`.

## 3. Wireshark with USBPcap

1. Download the Windows x64 installer from wireshark.org.
2. During installation, when it offers additional components, tick **USBPcap**.
3. **Restart the PC.**
4. Open Wireshark: the interface list must show `USBPcap1`, `USBPcap2`…
   When you start a USB capture, Windows asks for administrator permission:
   accept it.

USBPcap has a signed driver and works with Secure Boot enabled.

## 4. VitalRecorder

Download it from vitaldb.net and install it. The BIS device is added in
VitalRecorder on the adapter's COM port (step 5).

## 5. The USB-RS232 adapter

1. Plug it in and open Device Manager → **Ports (COM & LPT)**. Note its number
   (for example, `COM3`). It must not show a yellow warning.
   - With a Prolific adapter, a yellow warning usually means an old or
     counterfeit chip that current drivers reject. Replace it with an FTDI one.
2. **If it is FTDI:** open Properties → Port Settings → Advanced and set
   **Latency Timer: 1 ms**. This makes the capture timestamps more precise.
3. **Keep Windows from putting it to sleep during captures:**
   - Power Options → Change plan settings → Change advanced power settings →
     USB settings → **USB selective suspend setting: Disabled**.
   - In the same plan, make sure the computer does not go to sleep while you
     capture.
4. If you will connect the BIS with the sensor on a person, use an adapter with
   galvanic isolation. With a test sensor on the bench, it is not needed.

## 6. Check

From the `gwi_ma` folder, with the adapter plugged in:

```powershell
py -m src.utils.check_setup
```

Everything must show `[OK]`, except perhaps a `[WARN]`. If there is a `[FAIL]`,
the message itself says how to fix it.

## 7. Dry run without the BIS

Check the whole capture chain before going to the monitor.

1. **Set up a loop:**
   - with one adapter, join pins 2 and 3 of its DB-9 connector with a wire or a
     clip (a loopback plug);
   - with two adapters, join them with a null-modem cable.
2. In Wireshark, start capturing on the `USBPcapN` where the adapter is. If you
   do not know which one it is, try them one by one: it is the one that shows
   traffic in step 3.
3. Run the loopback test. With one adapter, give the same port twice:

```powershell
py -m src.utils.serial_loopback COM3 COM3 --sweep 9600,57600 --frames 50
```

   With two adapters: `py -m src.utils.serial_loopback COM3 COM4 --sweep 9600,57600 --frames 50 --both`

4. Stop the capture in Wireshark and save it as `dumps\dry_run.pcapng`, inside
   the `gwi_ma` folder. The `dumps` folder is never pushed to the repository.
5. Rebuild the conversation:

```powershell
py -m src.acquisition.usbpcap_conversation dumps\dry_run.pcapng dumps\dry_run
```

**Expected result:**
- the loopback test ends in `RESULT: OK`;
- the extractor shows the port settings (9600 and 57600, 8N1);
- with one adapter, the bytes sent (H2D) and received (D2H) match.

This shows that the adapter's capture is rebuilt correctly before putting it in
front of a device.

## Reminder

The repository is public. Captures, `.vital` files and any patient data stay in
`dumps\` or outside the repository, and are never pushed.
