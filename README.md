# ModAVD InstallerX 镜像 / ModAVD InstallerX Mirror

## 中文

这个仓库为 ModAVD 整包原样镜像 [InstallerX-Revived](https://github.com/wxxsfxyzm/InstallerX-Revived) 上游正式版。我们不修改代码、不重编、不重签上游 APK。

镜像采用与上游正式 Release 完全相同的 tag，例如 `26.09`。不镜像草稿或预发布。每个 Release 包含：

- 上游发布的 `InstallerX-Revived-online-<tag>.apk`，字节不变；
- 由同一上游 tag 对应的提交生成的源码包，文件名带有提交短号；
- 用于校验这两个文件的 `SHA256SUMS.txt`。

各 Release 的说明会列出上游版本、提交和上游 Release 链接。InstallerX-Revived 采用 [GNU GPL v3](LICENSE)。

## English

This repository mirrors official upstream [InstallerX-Revived](https://github.com/wxxsfxyzm/InstallerX-Revived) releases for the ModAVD package. We do not change the source, rebuild the APK, or re-sign it.

Each mirror uses the exact upstream stable release tag, such as `26.09`; drafts and prereleases are not mirrored. Each release includes:

- The byte-identical upstream `InstallerX-Revived-online-<tag>.apk`;
- A source archive of the commit resolved from that same upstream tag, with a short commit ID in its filename;
- `SHA256SUMS.txt` for the two files.

Each release note identifies the upstream version and commit and links to the upstream release. InstallerX-Revived is licensed under the [GNU GPL v3](LICENSE).
