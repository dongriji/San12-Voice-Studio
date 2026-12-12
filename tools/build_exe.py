# -*- coding: utf-8 -*-
"""把程序打包成单文件 exe（带图标、双击即开、不弹黑窗口）。

打的是一份「onefile + noconsole」：
  --onefile    最终只有一个 exe，不用带一堆 dll 文件夹
  --noconsole  不弹命令行黑窗口（这是当初用 .bat 的丑点）
  --icon       直接把 assets/app.ico 作为 exe 的图标资源

打进包里的只有运行时真正要用的东西：
  assets/app.ico + assets/png/   （窗口图标兜底用）
  data 里 4 个种子 json          （首次运行复制到 exe 旁边）
不含 all_voice.csv/xlsx、p0_report.txt、source_icon.jpg —— 这些是给人看的，
程序运行时不读。

运行：
    python tools/build_exe.py                # 直接产到项目根目录
    python tools/build_exe.py build/dist_new # 产到指定目录（根目录的 exe 正开着时用）
输出：
    三国志12威力加强版武将声音修改工具.exe（默认与 data/ assets/ 同级）
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = '三国志12威力加强版武将声音修改工具'

SEEDS = ('number_names.json', 'orig_tables.json', 'gen_base.json', 'custom_rows.json')

EXCLUDES = [
    'PIL', 'numpy', 'pandas', 'matplotlib', 'scipy', 'PyQt5', 'PySide2',
    'setuptools', 'pip', 'pydoc_data', 'unittest', 'email', 'http', 'xml',
]


def check_toolchain():
    """打包前自检：PyInstaller 能不能在**这台机器的 Python** 上跑起来。

    本机是 Python 3.14.0a5（alpha），而 PyInstaller 6.22 的 bytecode 模块按名字
    硬取 3.14 正式期才加的指令（LOAD_FAST_BORROW 等），导入时就 KeyError。
    已经在 site-packages/PyInstaller/depend/bytecode.py 打了本地补丁（让我改的
    opmap 变成「查不到返回 -1」），原文件备份在 bytecode.py.orig。
    这里只做验证：一旦 PyInstaller 被重装／升级，补丁会丢，这里会立刻报出来。
    """
    import sys
    print('Python:', sys.version.split()[0], '(%s)' % sys.executable)
    try:
        from PyInstaller.depend import bytecode  # noqa: F401  导入即触发那段模板编译
    except KeyError as e:
        raise SystemExit(
            'PyInstaller 与本机 Python 版本不兼容，缺指令名 %s。\n'
            '修法：编辑 PyInstaller/depend/bytecode.py，把\n'
            '    opmap = getattr(dis, "_all_opmap", dis.opmap)\n'
            '改成「查不到返回 -1」的 dict 子类（见 README「打包成 exe」一节），\n'
            '或者换一个正式版 Python（3.12/3.13）来打包。' % e
        )
    except Exception as e:
        raise SystemExit('PyInstaller 不可用：%s' % e)
    print('PyInstaller: OK')


def main():
    os.chdir(ROOT)
    ico = os.path.join(ROOT, 'assets', 'app.ico')
    if not os.path.exists(ico):
        raise SystemExit('缺 assets/app.ico，先跑 tools/build_icon.py')
    snd_dll = os.path.join(ROOT, 'assets', 'bin', 'libsndfile_x64.dll')
    if not os.path.exists(snd_dll):
        raise SystemExit('缺 assets/bin/libsndfile_x64.dll（音频转 g1l 用）')

    # 可选第一个参数 = 输出目录。根目录的 exe 正在运行（用户开着窗口）时，
    # 覆盖会失败，此时先产到别处，等窗口关掉再拷过去。
    dist = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else ROOT
    if not os.path.isdir(dist):
        os.makedirs(dist)

    check_toolchain()

    cmd = [
        '--noconfirm', '--clean',
        '--onefile', '--noconsole',
        '--name', NAME,
        '--icon', ico,
        # 默认产到项目根目录：exe 与 data/、assets/ 同级，
        # 这样它复用的是现有 data/（含用户改动记录），而不是另开一份。
        '--distpath', dist,
        '--workpath', os.path.join(ROOT, 'build'),
        '--specpath', os.path.join(ROOT, 'build'),
        '--add-data', '%s%sassets' % (ico, os.pathsep),
        '--add-data', '%s%spng' % (os.path.join(ROOT, 'assets', 'png'), os.pathsep),
        # 音频编码器：ctypes 动态加载，PyInstaller 分析不到，必须显式带上
        '--add-binary', '%s%sassets/bin' % (snd_dll, os.pathsep),
    ]
    for name in SEEDS:
        cmd += ['--add-data', '%s%sdata' % (os.path.join(ROOT, 'data', name), os.pathsep)]
    for mod in EXCLUDES:
        cmd += ['--exclude-module', mod]
    cmd.append(os.path.join(ROOT, 'main.py'))

    print('开始打包…（第一次大约要一两分钟）')
    from PyInstaller.__main__ import run
    try:
        run(cmd)
    except SystemExit as e:
        if e.code:
            raise SystemExit('打包失败，返回码 %s' % e.code)
    except Exception:
        import traceback
        traceback.print_exc()
        raise SystemExit('打包失败')

    exe = os.path.join(dist, NAME + '.exe')
    if not os.path.exists(exe):
        raise SystemExit('没找到产物：%s' % exe)
    print('\n好了：%s' % exe)
    print('大小：%.1f MB' % (os.path.getsize(exe) / 1048576.0))
    return 0


if __name__ == '__main__':
    sys.exit(main())
