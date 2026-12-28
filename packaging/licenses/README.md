# Bundled Git

Natsum ships the platform archive from [dugite-native v2.56.1-1](https://github.com/desktop/dugite-native/releases/tag/v2.56.1-1). The archive names and SHA-256 digests are in `docs/desktop-assets-lock.json`. The distribution includes the original license texts. Upstream source at the corresponding revisions is available here.

- [dugite-native build scripts and source selection](https://github.com/desktop/dugite-native/tree/v2.56.1-1)
- [Git v2.56.1](https://github.com/git/git/tree/v2.56.1)
- [Git for Windows v2.56.1.windows.1](https://github.com/git-for-windows/git/tree/v2.56.1.windows.1)
- [Git LFS v3.8.1](https://github.com/git-lfs/git-lfs/tree/v3.8.1)
- [Git Credential Manager v2.9.1](https://github.com/git-ecosystem/git-credential-manager/tree/v2.9.1)

Natsum keeps Git executables unchanged. On Linux and macOS the installer restores relative links inside the Git directory. On Windows the included GNU Bash executable also has the `bash.exe` name. The Windows archive includes its original dependency licenses and distribution information.
