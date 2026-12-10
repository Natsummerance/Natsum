# 热修并入打包链验证（2026-12-10，task-4）

## 结论
本轮 8 个热修后端文件已全部进入打包链；`.release/core.zip` 已用当前源树重新生成并逐项验证。
应用下次升级（重打包生成新版本目录）时热修不会丢失。运行实例（pid 76158，版本树
f1231c54…）全程未重启、未覆盖。

## 打包链核对结果（packaging/core.py，注：任务书中 backend/packaging/core.py 实为 packaging/core.py）
- `backend/natsum-service/` 与 `backend/natsum-core/src/` 为**整目录拷贝**（core.py 第 59–61 行
  `tree(ROOT/"backend"/part)`），非逐文件 allowlist，8 个热修文件天然在链内。
- tree() 过滤规则：隐藏文件、`*.map/*.pyc/*.tsbuildinfo`、`test_*` 前缀、
  `{.git,__pycache__,node_modules,.cache,test,tests,fixtures,coverage}` 目录——8 个热修文件均不命中。
- 逐文件 allowlist 的先例教训（dsh presets.patch.yml）对应 `required` 守卫列表：
  titles.py、upstream-services.mjs 已在 required 中；其余 6 个此前**无守卫**。
- `.release` 拷贝流程：`packaging/desktop.py install_code()` 以
  `sha256(core.sha256 + kernels.sha256)` 命名版本目录并解压 core.zip；
  `packaging/electron-mac.mjs` 额外校验 core.zip 内容与源树一致
  （"Rebuild the complete canonical core before packaging"）。
- 版本目录推导实证：`sha256(81ce8af4…(旧 core digest) + 1d905098…(kernel digest))`
  = `f1231c540a77c33fd083c864345a8769dc10459f9bdd0982a1ac43c5ab55dfb1`，与运行版本树目录名一致。
- 发现旧 `.release/core.zip`（16:14，digest 81ce8af4…）内容落后于 20:34–21:28 的热修
  （如 native_history.py：zip 内 15e2706b… vs 源树/运行树 2c452113…）——若不重打包，
  升级会用旧内容覆盖热修。本次已重打包修复。

## 改动清单
- `packaging/core.py`：`required` 列表新增 6 个热修文件守卫（native_history.py、
  native_services.py、native_projection.py、remote.py、service-events.mjs、services-jsonl.mjs），
  附注释说明 presets.patch.yml 教训；今后任一文件被过滤规则或目录调整排除时打包立即报错。
- 重新生成 `.release/core.zip`（13643 文件）与 `.release/core.sha256`。

## 打包与验证输出
```
$ python3 packaging/core.py --check
{"application_files": 13643, "required_files": 43, "archive_written": false}

$ python3 packaging/core.py
Packed 13643 application files
core.sha256: a31249fc3b05839a9cedc862557d77148e36106637afff9c97f83d7a1b2bc5a4  core.zip  （与 zip 实测一致）
```
新 core.zip 内 8 个热修文件与源树 md5 逐一比对（同时与运行树 f1231c54 一致）：
```
MATCH backend/natsum-service/native_history.py      2c45211353e3a5c52a60dd01c3edd4ef
MATCH backend/natsum-service/native_services.py     440bc0542845b3f2d392d76000a3a7ef
MATCH backend/natsum-service/native_projection.py   7406625ddf4826c31c062c298c4906fa
MATCH backend/natsum-service/remote.py              8ebe35250a377068e917cbb60e42c99b
MATCH backend/natsum-service/titles.py              b6cba19a05c72177d2ee8fa94ad68499
MATCH backend/natsum-core/src/service-events.mjs    d1cb4fd9eb1fb3c5b05362b661862b46
MATCH backend/natsum-core/src/services-jsonl.mjs    92fa4092f43808e41459aceb86dbeb1f
MATCH backend/natsum-core/src/upstream-services.mjs 66c1ca767522bd4f7bc0e4df6ca99b7b
```
新 zip 与运行树 f1231c54 文件集对比：新 zip 为真子集（新增 0）；差异 59461 项全部可解释——
node_modules 46921 + runtime/deps 1082 + runtime/py-services 511 由 kernels.tgz 在
install_code() 时另行解压提供；frontend/gloom-app 8652 与 backend/natsum-electron 2273
均为 `.map` 源映射（现 core.py 主动跳过，旧 zip 由更早版本脚本构建故含有）。

## 备注
- `electron-mac.mjs` 新鲜度检查中 `frontend/gloom-app/natsum-web-dist/assets/electron/natsum.html`
  一项为预期差异：21:26 的前端重建（非 Electron 构建）已移除 assets/electron/ 子树；
  Electron 打包流程会先暂存 Electron 渲染器（core.py 第 84–85 行 --electron 断言），不受影响。
- 未触碰：版本树 f1231c54…/5436eef…、应用进程（pid 76158）、/Applications/Natsum.app 内 core.zip
  （应用包内仍是旧 digest 81ce8af4…，下次构建应用时才会带入 a31249fc…）。