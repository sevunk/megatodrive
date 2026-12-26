# megatodrive

Download public MEGA files/folders to Google Drive from Google Colab,
using the official MEGAcmd client.

[![Open in Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/sevunk/megatodrive/blob/main/megatodrive.ipynb)

## How to use

Run the three cells in order:

1. **Install MEGAcmd** — installs the official `megacmd` package from
   MEGA's signed apt repository for the detected Colab OS
   (Ubuntu 22.04/24.04, Debian 12). Re-running is safe; an existing
   installation is kept.
2. **Mount Google Drive** — normal Colab sign-in; the mount is checked
   to exist and be writable.
3. **Download** — paste a full public MEGA link, for example
   `https://mega.nz/file/FILEID#DECRYPTIONKEY` (placeholder), choose a
   destination folder inside MyDrive, and run.

## Safety and reliability

- No third-party code is downloaded or executed; packages come only
  from MEGA's official repository, verified by apt against MEGA's
  signing key. System libraries are never downgraded.
- Destinations are confined to the mounted Drive; paths with spaces
  work. Link decryption keys are redacted from logs.
- Downloads land in a per-job staging folder
  (`.megatodrive-staging/`) inside the destination and are moved into
  place only after `mega-get` exits successfully, so partial files
  never look like finished downloads.
- Existing files are never silently overwritten. Conflict policy:
  **Skip** (default) leaves the existing file and reports it, or
  **Rename** saves the new file as `name (1).ext`, etc.
- An optional rename applies only to a single completed file/folder
  and must be a plain file name.
- Job state (`.megatodrive-state.json` in the destination) records
  completed files with sizes, so re-running the same link does not
  download duplicates. Partial data is kept in staging for retry;
  resume across different Colab runtimes is not guaranteed.
- Cancelling stops only this job's own `mega-get` process.

## Limitations

- Public links only; no MEGA account login, no quota bypass. MEGA
  transfer quota, link expiry, and Colab session/storage limits still
  apply and are reported as failures, not hidden.
- Completion is verified by the `mega-get` exit code plus the
  completed-file move. No independent size metadata is available from
  a public link without an account, so that limitation is stated in
  the final status instead of claiming full verification.
- Final status is one of: `completed`, `failed`, `cancelled`, or
  `incomplete-unverified`.
