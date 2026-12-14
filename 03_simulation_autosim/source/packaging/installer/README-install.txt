AutoSim __VERSION__ — 安装说明
================================

安装
----
双击 AutoSim-Setup-__VERSION__.exe 即开始安装（无需管理员权限）。
默认安装目录：%LOCALAPPDATA%\Programs\AutoSim
（即 C:\Users\<你的用户名>\AppData\Local\Programs\AutoSim）

安装程序会：
  * 复制程序文件到上面的目录；
  * 创建开始菜单和桌面快捷方式 “AutoSim”；
  * 在“设置 → 应用”里注册 AutoSim，便于卸载；
  * 安装完成后自动启动 AutoSim。

升级
----
直接运行新版本的安装包即可覆盖安装。AI/API 配置保存在
%APPDATA%\AutoSim\agent_config.json，升级不会删除。

卸载
----
方式一：Windows 设置 → 应用 → 已安装的应用 → AutoSim → 卸载。
方式二：运行安装目录下的 uninstall.cmd。
卸载时会询问是否删除 %APPDATA%\AutoSim 中的配置（默认保留）。

运行要求
--------
  * Windows 10/11 x64；
  * nTop 6.1.2（ntopcl.exe + ntop.exe；不要求固定安装目录）；
  * ANSYS Fluent 2025 R2（fluent.exe；不要求固定安装目录）；
  * 路径自动查找顺序：参数表 fluent.exe → 环境变量
    AUTOSIM_NTOPCL / AUTOSIM_NTOP_GUI / AUTOSIM_FLUENT →
    %APPDATA%\AutoSim\paths.json → PATH → 常见安装目录；
  * 如果自动查找失败，可在 %APPDATA%\AutoSim\paths.json 写入：
    {"ntopcl": "D:\\...\\ntopcl.exe",
     "ntop":   "D:\\...\\ntop.exe",
     "fluent": "D:\\...\\fluent.exe"}
  * 源码模式可运行 `python run.py --check-env` 检查三个工具是否都能找到。

核数
----
  * Fluent 三个阶段的 `-tN` 都读取参数表 `fluent.threads`；
  * 模板默认 32，如果本机核数较少，请把 `params.fluent.template.yaml`
    里的 `threads` 改成实际核数（例如 8、16），避免 Fluent 因超核数失败。

数据与案例
----------
安装包不包含 cases\ 里的历史案例；软件新建的案例默认写到
“输出目录\cases\<案例编号>”。需要从源码目录迁移案例时，直接复制整个
案例文件夹即可。

更多说明见安装目录下的 README.md 与 NOTES.md。
