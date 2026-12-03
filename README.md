# LV Motion

LV Motion is an application for reconstructing left ventricular surface motion from paired endocardial and epicardial triangle meshes at multiple cardiac phases. It deforms a selected reference mesh pair to match the target phases so that the same reference mesh vertices can be tracked through the reconstructed cardiac cycle.

The app supports the following features:

- Run LDDMM registration with all parameters fixed at user-specified values, or use Optuna’s Tree-structured Parzen Estimator (TPE) to search selected parameters while keeping the rest fixed.
- Use Tight-Inclusion to perform continuous collision detection along the mesh trajectories, which enables IPC-based repair so that the app attempts a correction when contact is detected and a valid correction can be found.
- Interpolate periodic motion using PCHIP or a periodic cubic spline, compare registered surfaces with target surfaces, as well as export reconstructed motion data, distance measurement metrics, videos, and run logs.

[Quick Start](#quick-start) · [Tutorial](#tutorial) · [Citations](#citations)

## Quick Start

### Install manually

**Prerequisites**

- Windows 11 x64 and a writable local folder.
- [Git for Windows][git] and a Conda distribution such as [Miniforge][miniforge]. Locate `python.exe` in the Conda base environment.
- Enabling GPU acceleration requires a compatible NVIDIA GPU and driver.

**1. Set up the app**

Copy the HTTPS clone URL from the repository’s **Code** menu. Open Windows PowerShell in the folder where you want to clone the repository and replace the two placeholders below.

```powershell
git clone '<repository HTTPS URL>' lv-motion
Set-Location .\lv-motion\lv-app
$CondaPython = '<path to Conda base>\python.exe'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\Configure-LVMotion.ps1 -CondaPython $CondaPython
```

Setup needs internet access to download dependencies. It creates an isolated runtime under `lv-app`, builds the Deformetrica and KeOps wheels locally, and builds the desktop frontend. `-ExecutionPolicy Bypass` applies only to the PowerShell process launched by each command.

**2. Verify the installation and start the app**

From `lv-app`, run the dependency check. If it passes, start the app.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\Check-LVMotion.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\Start-LVMotion.ps1
```

After setup, you can also launch the app using the **LV Motion** shortcut in `lv-app`. Follow the [tutorial](#tutorial) to run a registration and export the results.

If setup reports that no drive letter is available, free one and rerun the configure command. For other setup errors, use the reported stage and error message to identify what to fix before retrying.

### Ask an agent to install

Replace `<REPOSITORY_URL>` with the repository’s HTTPS clone URL, then paste the prompt into an agent with access to Windows PowerShell.

```text
Install LV Motion from <REPOSITORY_URL> on this Windows 11 x64 machine. Clone the repository into a folder I choose, or use my existing checkout if I provide one.

Follow “Install manually” in README.md. Check the prerequisites and ask before installing any that are missing. Run Configure-LVMotion.ps1 with the Conda base python.exe, then run Check-LVMotion.ps1.

Keep setup changes within the checkout and its temporary directories. Preserve my existing environments, system settings, and run data.

Report the checkout path, whether verification passed, and how to launch the app. If setup fails, give the failing step, the relevant error, and the next action.
```

## Tutorial

The following tutorial uses the [synthetic LV meshes](examples/synthetic-lv-mesh-data/). The dataset provides paired endocardial and epicardial surface meshes at CTA0, CTA35, and CTA70 and was generated specifically for this tutorial.

### Import Meshes

1. Click **Choose Folder** and select `examples/synthetic-lv-mesh-data` from the repository root. After selection, the button changes to **Add Folder**.
2. Check that each endocardial file is paired with the epicardial file that has the same phase label. Corresponding rows define the pairs. If your own files need manual pairing, adjust the grouping or row order.
3. Set **Reference phase** to **Phase 1** for this example. Click **Continue** to validate the input.

### Parameter Settings

1. Keep all LDDMM parameters on **Fixed**. Enter `0.24` for **Deformation Kernel Width**, `0.5` for **Attachment Kernel Width Ratio**, `12` for **Max Iterations**, and `5` for **Number of Time Points**. To try TPE on a separate run, switch the parameter you want to tune to **Search**, enter its lower and upper bounds, and choose **Time Limit** or **Trial Limit** under **TPE Stop Condition**. Leave the remaining parameters fixed.
2. In **Compute Device**, choose **CPU** and set **CPU Threads** to `4` or fewer, subject to any lower limit shown by the app. Choose **GPU** for a GPU-based run when the app reports a compatible device.
3. Keep **Tight-Inclusion** and **IPC** enabled under Intersection Handling. Tight-Inclusion checks the mesh trajectories for contact, while IPC lets the app attempt a repair when contact is detected. If geometry validation fails, the run status and log report the failure.
4. Keep **Motion Interpolation** enabled, select **Periodic PCHIP**, and set **Samples per Cycle** to `20`. Click **Continue**.

### Output Settings

1. Use **Browse** to select a writable output folder.
2. In **Output Files**, choose **Whole LV motion video** in MP4, **Reconstructed motion data**, **Quality report**, and **Run log** for the example. You can also choose to export the endocardial and epicardial surface motion videos.
3. Use **Preview** to inspect the reference surfaces. Under **Video Settings**, set the playback duration to `1` second and the frame rate to `6` fps for a short example video. Click **Next**.

| Example output | Contents |
| --- | --- |
| `whole_lv_motion.mp4` | Whole left ventricle motion video |
| `reconstructed_motion.npz` | 	Numerical motion reconstructed over one cardiac cycle |
| `surface_distance_metrics.csv` | Surface distance measurements by phase, surface, and direction |
| `run_log.txt` | Messages and diagnostics for the run |

### Review and Run

1. Check the paired phases, reference phase, parameter values, compute device, interpolation, and output folder. Click the **Edit** button beside a section to change any parameter settings.
2. Click **Start Run** to run the whole pipeline.

### Run Progress

1. Click **View Log** to inspect solver updates and geometry diagnostics. If the run fails, use the log to identify the cause.

### Run Summary

1. Under **Exported Files**, confirm the exported files and output folder.
2. Open **Registration Visualization**, then choose a target phase and surface. The view compares the registered mesh against the target outline.
3. Select **Open Quality Report** to view detailed distance metrics for assessing registration quality.


## Citations

When reporting results obtained with LV Motion, include the software version and cite the references relevant to your workflow.

| Component | Role in LV Motion | References |
| --- | --- | --- |
| Surface registration | Deformetrica performs LDDMM registration with a varifold attachment term for surface matching. | [Beg et al. (2005)][lddmm], [Bône et al. (2018)][deformetrica], [Charon and Trouvé (2013)][varifold] |
| Hyperparameter search | Optuna uses the Tree-structured Parzen Estimator (TPE) to tune selected registration parameters when Search is enabled. | [Bergstra et al. (2011)][tpe], [Akiba et al. (2019)][optuna] |
| Collision detection | Tight-Inclusion checks mesh trajectories for contact using continuous collision detection. | [Wang et al. (2021)][tight-inclusion] |
| Contact repair | LV Motion uses primitives from [IPC Toolkit][ipctk] to compute local mesh corrections near detected contacts. | [Li et al. (2020)][ipc] |
| Kernel evaluation | KeOps evaluates the attachment and deformation kernels used in registration. | [Charlier et al. (2021)][keops] |

## Licenses

The app’s original code and documentation are available under the [MIT License](LICENSE). The [synthetic example meshes](examples/synthetic-lv-mesh-data/) are available under CC0. See [Third-party notices](THIRD_PARTY_NOTICES.md) for dependency terms, including the INRIA Non-Commercial License that covers Deformetrica and its modifications.

[git]: https://gitforwindows.org/
[miniforge]: https://github.com/conda-forge/miniforge#install
[lddmm]: https://doi.org/10.1023/B:VISI.0000043755.93987.aa
[deformetrica]: https://doi.org/10.1007/978-3-030-04747-4_1
[varifold]: https://doi.org/10.1137/130918885
[tpe]: https://proceedings.neurips.cc/paper_files/paper/2011/hash/86e8f7ab32cfd12577bc2619bc635690-Abstract.html
[optuna]: https://doi.org/10.1145/3292500.3330701
[tight-inclusion]: https://continuous-collision-detection.github.io/tight_inclusion/
[ipc]: https://ipc-sim.github.io/
[ipctk]: https://github.com/ipc-sim/ipc-toolkit
[keops]: https://jmlr.org/papers/v22/20-275.html
