# Installing beamplan (first time)

beamplan runs on your own computer and is used in your web browser. Nothing is uploaded to the
internet: your GXT files and results stay on your computer. You need Python, installed once,
and the beamplan folder.

## Windows

### 1. Install Python (one time only)

1. Go to https://www.python.org/downloads/ and click the yellow **Download Python 3.x** button.
   Any version 3.10 or newer works.
2. Run the downloaded installer. On the first screen, **tick "Add python.exe to PATH"** at the
   bottom. This is the step people most often miss. Then click **Install Now**.
3. Check it: press the Windows key, type `powershell`, open **Windows PowerShell** and type:

   ```bash
   python --version
   ```

   It should print `Python 3.x.x`. If the Microsoft Store opens instead, Python was installed
   without "Add to PATH". Run the installer again, choose **Modify**, then **Next**, tick
   **Add Python to environment variables**, and click **Install**.

### 2. Get beamplan

1. Open https://github.com/fj0389/beam_numbering_and_freq.plan
2. Click the green **Code** button, then **Download ZIP**.
3. In your Downloads folder, right-click the ZIP and choose **Extract All…**. Pick a simple place,
   e.g. `Documents\beamplan`. Do not run the tool from inside the ZIP without extracting it.

### 3. Start it

Open the extracted folder (the one that contains `start_web.bat`) and **double-click
`start_web.bat`**.

* The first start installs the libraries, which takes a few minutes and needs internet. Later
  starts take a few seconds.
* Your browser opens the tool at http://127.0.0.1:8050.
* **Keep the black window open** while you work. Closing it stops the tool.
* If Windows shows "Windows protected your PC", click **More info**, then **Run anyway**.

## macOS

### 1. Install Python (one time only)

1. Go to https://www.python.org/downloads/ and download the **macOS 64-bit universal2
   installer**. It works on both Apple-silicon (M1/M2/M3/M4) and Intel Macs.
2. Open the downloaded `.pkg` and click through the installer.
3. When it finishes, a Finder window opens. Double-click **Install Certificates.command** in it.
   This lets Python download the libraries.

(Python from Homebrew also works. The Python that macOS offers to install with the developer
tools also works, provided it is version 3.10 or newer.)

### 2. Get beamplan

1. Open https://github.com/fj0389/beam_numbering_and_freq.plan
2. Click the green **Code** button, then **Download ZIP**. Safari usually unzips it by itself.
   Otherwise, double-click the ZIP.
3. Move the folder somewhere simple, e.g. `Documents/beamplan`.

### 3. Start it

Open the folder and **double-click `start_web.command`**.

* **First time only:** macOS may say the file "cannot be opened because it is from an
  unidentified developer". In that case **right-click (or Control-click) the file, choose
  Open, then Open** again. On recent macOS versions, you may instead need to open **System
  Settings → Privacy & Security**, scroll down, click **Open Anyway** next to the message about
  `start_web.command`, and confirm.
* If it opens in a text editor instead of running, or says "permission denied", open
  **Terminal** (Applications → Utilities), type `bash ` (with a space), drag
  `start_web.command` into the Terminal window and press Return.
* The first start sets up a private Python environment in the folder (`.venv`) and installs the
  libraries, which takes a few minutes and needs internet.
* Your browser opens the tool at http://127.0.0.1:8050.
* **Keep the Terminal window open** while you work. Close it, or press Control-C, to stop.

## Using it

1. Upload the FWD (TX) and RTN (RX) GXT files, and optionally the link-budget import template.
2. Enter the allowed frequency ranges and the payload parameters (polarisations, TWTAs, TWTA
   maximum bandwidth, spacing between shared beams). Optionally tick the gateway plan.
   Optionally upload a contour plot picture (PNG / JPEG, e.g. from SatSoft) to get it back with the
   beam numbers written on it.
3. Click **Run analysis**. Results appear on the right, with download buttons for the Excel,
   Visio and PNG files.

Uploaded files and results are kept in a `.beamplan_web` folder in your home folder, so you can
re-run with other inputs without uploading again. Delete that folder at any time to clean up.

## Updating to a newer version

Download the ZIP again and replace the old folder, then start the tool the same way. New
libraries, if any, are installed automatically at the next start. On a Mac you can keep the old
`.venv` folder or let it be recreated.

## Troubleshooting

| Problem | Fix |
|---|---|
| `python is not recognized` / Store opens (Windows) | Reinstall Python with **Add python.exe to PATH** ticked (see step 1) |
| `No module named beamplan` | Start the tool from the folder that contains `start_web.bat` / `start_web.command` and the `beamplan` folder. Do not run it from inside the ZIP |
| `SSL: CERTIFICATE_VERIFY_FAILED` during install (Mac) | Run **Install Certificates.command** from Applications → Python 3.x |
| Install fails on a company laptop | Your network may block the Python package server (pypi.org). Ask IT to allow it, or install on a network that permits it |
| Red text "WARNING: This is a development server" | Normal, ignore it. The tool only listens on your own computer (127.0.0.1) |
| Browser does not open | Open http://127.0.0.1:8050 yourself while the window is running |
| `Address already in use` | The tool is already running in another window. Use that one, or close it first |
| Visio file | Open the `.vsdx` with Microsoft Visio (Windows, or Visio for the web on a Mac). Visio has no desktop app for macOS |
