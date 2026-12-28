"""Windows packaging patch for @deepseek-ai/libreoffice-kit 0.2.4 (MPL-2.0).

Apply only to the private Windows staging tree. Reuse the upstream operation's
junction and its cleanup for the program, its resources and the helper itself.
"""
import hashlib

UPSTREAM = {
    'index.js': '26f584e0522be56ca8dfbea381f540ce872b2b3f654ce861859d3b28b8788122',
    'editor.js': 'efc66ea48855bcab383edccc0dd94a9bb2e6ae117bffd1d4236cda69efac9db6',
    'cli.js': '5308158575d626ea7438d4b316430cb041f2151a4534af167fc863999a347e8a',
}

PATCHED = {
    'index.js': 'c287c4ee128a182bf2337d06fb131787d99752f18277372833e0b0457aeee5af',
    'editor.js': '31e347077be08c412302322da3d96944420a321ecfdd267fcfd3f2da88d6827c',
    'cli.js': 'a6fbc62532c566681599129c5e5c625531e152818a315f2f0767e11d3ad51373',
}

# The engine root can fit MAX_PATH while the resources below program/share
# do not. Count the separator as well, in the same UTF-16 units as Win32.
MAX_SUFFIX = 80
CHANGES = (
    (b'engine.executable.length < 260 && engine.programDirectory.length < 260',
     f'engine.root.length + {MAX_SUFFIX} < 260'.encode()),
    (b'const executable = join(profile, "dsoffice.exe");\n'
     b'\t\tawait copyFile(engine.executable, executable, constants.COPYFILE_EXCL);',
     b'const executable = join(root, relative(engine.root, engine.executable));'),
    (b'owns the temporary executable and junction.', b'owns the temporary engine junction.'),
)


def patched(source, name):
    if hashlib.sha256(source).hexdigest() != UPSTREAM[name]:
        raise ValueError('Recheck the Windows Office patch for ' + name)
    for before, after in CHANGES:
        if before not in source:
            raise ValueError('Unexpected Office source in ' + name)
        source = source.replace(before, after)
    if hashlib.sha256(source).hexdigest() != PATCHED[name]:
        raise ValueError('Unexpected Office patch in ' + name)
    return source


def apply(kit):
    engine = kit.with_name(kit.name + '-win32-x64')
    if not (engine/'bin/dsoffice.exe').is_file() or not (engine/'program/program').is_dir():
        raise ValueError('Unexpected Windows Office engine layout')
    for resource in (engine/'program').rglob('*'):
        path = '/' + resource.relative_to(engine).as_posix()
        if len(path.encode('utf-16-le')) > 2 * MAX_SUFFIX:
            raise ValueError('Recheck Office resource path budget: ' + path)
    changes = {}
    for name in UPSTREAM:
        file = kit/'lib'/name
        changes[file] = patched(file.read_bytes(), name)
    for file, data in changes.items():
        file.write_bytes(data)
