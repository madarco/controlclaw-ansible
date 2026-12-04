#!/usr/bin/env python3
"""cc-oci-unpack keeps every write, delete and link inside the root, and swaps a tree only once it is
whole and the image is what the unit expects.

Run from the repo root: python3 -m unittest tests/test_cc_oci_unpack.py

Crafted tar layers are applied with the shipped script's own functions (loaded from
roles/controlclaw/files/cc-oci-unpack); nothing is fetched from a registry: `unpack` takes the layers
from a stub.
"""
import importlib.machinery
import importlib.util
import io
import json
import os
import stat
import tarfile
import tempfile
import unittest
from pathlib import Path

PATH = Path(__file__).resolve().parents[1] / 'roles/controlclaw/files/cc-oci-unpack'
loader = importlib.machinery.SourceFileLoader('cc_oci_unpack', str(PATH))
spec = importlib.util.spec_from_loader('cc_oci_unpack', loader)
oci = importlib.util.module_from_spec(spec)
loader.exec_module(oci)

DIGEST = 'sha256:' + 'a' * 64
DIGEST2 = 'sha256:' + 'b' * 64
EXPECT = {'Entrypoint': ['/usr/local/bin/open-connector'], 'Cmd': ['serve'], 'WorkingDir': '/app',
          'User': ['', 'root', '0'], 'EnvNames': ['PATH', 'NODE_ENV'], 'EnvRequired': ['NODE_ENV=production']}
CONF = {'Entrypoint': ['/usr/local/bin/open-connector'], 'Cmd': ['serve'], 'WorkingDir': '/app', 'User': None,
        'Env': ['PATH=/usr/bin', 'NODE_ENV=production']}


def layer(*members) -> bytes:
    """A tar from (name, kind, extra) tuples: kind is file, dir, sym, hard, chr or fifo."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w') as t:
        for name, kind, extra in members:
            ti = tarfile.TarInfo(name)
            data = b''
            if kind == 'file':
                data = (extra or 'x').encode()
                ti.size = len(data)
                ti.mode = 0o644
            elif kind == 'dir':
                ti.type = tarfile.DIRTYPE
                ti.mode = extra if extra is not None else 0o755
            elif kind == 'sym':
                ti.type = tarfile.SYMTYPE
                ti.linkname = extra
            elif kind == 'hard':
                ti.type = tarfile.LNKTYPE
                ti.linkname = extra
            elif kind == 'chr':
                ti.type = tarfile.CHRTYPE
                ti.devmajor, ti.devminor = 1, 3
            elif kind == 'setuid':
                data = b'x'
                ti.size = 1
                ti.mode = 0o4755
            t.addfile(ti, io.BytesIO(data) if data else None)
    return buf.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.top = Path(self.tmp.name)
        self.root = self.top / 'img' / 'rootfs'
        self.root.mkdir(parents=True)
        self.outside = self.top / 'outside'
        self.outside.mkdir()
        (self.outside / 'a').write_text('keep me')

    def tearDown(self):
        self.tmp.cleanup()

    def apply(self, data: bytes):
        p = self.top / 'layer.tar'
        p.write_bytes(data)
        oci.apply_layer(str(p), str(self.root))

    def refused(self, data: bytes):
        with self.assertRaises(oci.Refused):
            self.apply(data)
        self.assertEqual((self.outside / 'a').read_text(), 'keep me')
        self.assertEqual(sorted(os.listdir(self.outside)), ['a'])


class NothingLeavesTheRoot(Base):
    def test_a_whiteout_named_outside_is_refused(self):
        self.refused(layer(('../../outside/.wh.a', 'file', None)))

    def test_an_opaque_whiteout_named_outside_is_refused(self):
        self.refused(layer(('../../outside/.wh..wh..opq', 'file', None)))

    def test_a_whiteout_through_a_link_that_leaves_the_root_is_refused(self):
        self.apply(layer(('lnk', 'sym', '../../outside')))
        self.refused(layer(('lnk/.wh.a', 'file', None)))

    def test_a_whiteout_through_an_absolute_link_is_refused(self):
        self.apply(layer(('lnk', 'sym', str(self.outside))))
        self.refused(layer(('lnk/.wh.a', 'file', None)))

    def test_a_member_named_outside_is_refused_before_anything_is_deleted(self):
        self.refused(layer(('../../outside/a', 'file', 'new')))

    def test_an_absolute_member_name_is_refused(self):
        self.refused(layer((str(self.outside / 'a'), 'file', 'new')))

    def test_a_file_written_through_a_link_that_leaves_the_root_is_refused(self):
        self.apply(layer(('lnk', 'sym', '../../outside')))
        self.refused(layer(('lnk/a', 'file', 'new')))

    def test_a_hard_link_to_a_file_outside_is_refused(self):
        self.refused(layer(('h', 'hard', '../../outside/a')))
        self.assertFalse((self.root / 'h').exists())

    def test_a_hard_link_through_a_link_that_leaves_the_root_is_refused(self):
        self.apply(layer(('lnk', 'sym', str(self.outside))))
        self.refused(layer(('h', 'hard', 'lnk/a')))

    def test_a_whiteout_with_no_name_is_refused(self):
        self.apply(layer(('app', 'dir', None), ('app/x', 'file', 'one')))
        with self.assertRaises(oci.Refused):
            self.apply(layer(('app/.wh.', 'file', None)))
        with self.assertRaises(oci.Refused):
            self.apply(layer(('.wh.', 'file', None)))
        self.assertEqual((self.root / 'app/x').read_text(), 'one')

    def test_a_device_file_is_refused(self):
        with self.assertRaises(oci.Refused):
            self.apply(layer(('dev/null', 'chr', None)))
        self.assertFalse((self.root / 'dev' / 'null').exists())


class ALayerStillWorks(Base):
    def test_files_links_and_whiteouts_inside_the_root(self):
        self.apply(layer(('usr', 'dir', None), ('usr/bin', 'dir', None), ('usr/bin/node', 'file', 'n'),
                         ('bin', 'sym', 'usr/bin'), ('usr/local', 'dir', None),
                         ('usr/local/nodejs', 'sym', '/usr/bin/node'), ('usr/bin/node2', 'hard', 'usr/bin/node'),
                         ('etc', 'dir', None), ('etc/old', 'file', 'o'), ('etc/gone', 'file', 'g')))
        self.apply(layer(('etc/.wh.gone', 'file', None), ('etc/old', 'file', 'replaced')))
        self.assertEqual((self.root / 'usr/bin/node').read_text(), 'n')
        self.assertEqual(os.readlink(self.root / 'bin'), 'usr/bin')
        self.assertEqual(os.readlink(self.root / 'usr/local/nodejs'), '/usr/bin/node')
        self.assertEqual(os.stat(self.root / 'usr/bin/node2').st_ino, os.stat(self.root / 'usr/bin/node').st_ino)
        self.assertFalse((self.root / 'etc/gone').exists())
        self.assertEqual((self.root / 'etc/old').read_text(), 'replaced')

    def test_an_opaque_whiteout_empties_its_own_folder_only(self):
        self.apply(layer(('d', 'dir', None), ('d/x', 'file', None), ('e', 'dir', None), ('e/y', 'file', None)))
        self.apply(layer(('d/.wh..wh..opq', 'file', None)))
        self.assertEqual(os.listdir(self.root / 'd'), [])
        self.assertTrue((self.root / 'e/y').exists())

    def test_tmp_keeps_its_sticky_world_writable_mode_and_setuid_is_dropped(self):
        self.apply(layer(('tmp', 'dir', 0o1777), ('bin', 'dir', None), ('bin/su', 'setuid', None)))
        self.assertEqual(stat.S_IMODE(os.stat(self.root / 'tmp').st_mode), 0o1777)
        self.assertEqual(stat.S_IMODE(os.stat(self.root / 'bin/su').st_mode), 0o755)

    def test_a_file_replaces_a_link_without_touching_its_target(self):
        self.apply(layer(('lnk', 'sym', str(self.outside / 'a'))))
        self.apply(layer(('lnk', 'file', 'mine')))
        self.assertEqual((self.root / 'lnk').read_text(), 'mine')
        self.assertEqual((self.outside / 'a').read_text(), 'keep me')


class SwapAndVerify(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dest = Path(self.tmp.name) / 'connector-image'

    def tearDown(self):
        self.tmp.cleanup()

    def fetch(self, conf, files):
        data = layer(*[(n, 'file', c) for n, c in files])
        return lambda ref, digest: (conf, [lambda f: f.write(data)], digest)

    def unpack(self, digest, conf=CONF, files=(('app/x', 'one'),)):
        oci.unpack('registry.invalid/img', digest, str(self.dest), expect=EXPECT, fetch=self.fetch(conf, files))

    def test_an_unexpected_image_is_refused_before_the_running_tree_is_touched(self):
        self.unpack(DIGEST)
        first = os.path.realpath(self.dest / 'current')
        for bad in ({**CONF, 'Entrypoint': ['/bin/other']}, {**CONF, 'Env': CONF['Env'] + ['EXTRA=1']},
                    {**CONF, 'Env': ['PATH=/usr/bin']}, {**CONF, 'User': 'nobody'}):
            with self.assertRaises(oci.Refused):
                self.unpack(DIGEST2, conf=bad)
            self.assertEqual(os.path.realpath(self.dest / 'current'), first)
            self.assertEqual((self.dest / 'current/rootfs/app/x').read_text(), 'one')
        self.assertEqual(os.listdir(self.dest / 'trees'), [os.path.basename(first)])

    def test_the_tree_it_replaced_is_kept_and_older_ones_go(self):
        self.unpack(DIGEST)
        first = os.path.realpath(self.dest / 'current')
        self.unpack(DIGEST2, files=(('app/x', 'two'),))
        self.assertEqual((self.dest / 'current/rootfs/app/x').read_text(), 'two')
        self.assertTrue(Path(first, 'rootfs/app/x').exists())
        third = 'sha256:' + 'c' * 64
        self.unpack(third, files=(('app/x', 'three'),))
        self.assertFalse(Path(first).exists())
        self.assertEqual(len(os.listdir(self.dest / 'trees')), 2)

    def test_the_same_digest_is_not_fetched_again_but_still_checked(self):
        self.unpack(DIGEST)
        with self.assertRaises(oci.Refused):
            oci.unpack('registry.invalid/img', DIGEST, str(self.dest), expect={**EXPECT, 'Cmd': ['other']},
                       fetch=lambda *a: self.fail('fetched again'))
        oci.unpack('registry.invalid/img', DIGEST, str(self.dest), expect=EXPECT, fetch=lambda *a: self.fail('fetched again'))

    def test_a_layer_that_is_refused_leaves_no_new_tree(self):
        self.unpack(DIGEST)
        bad = layer(('../escape', 'file', 'x'))
        with self.assertRaises(oci.Refused):
            oci.unpack('registry.invalid/img', DIGEST2, str(self.dest), expect=EXPECT,
                       fetch=lambda ref, d: (CONF, [lambda f: f.write(bad)], d))
        self.assertEqual(len(os.listdir(self.dest / 'trees')), 1)

    def test_verify_refuses_a_tree_changed_since_it_was_unpacked(self):
        self.unpack(DIGEST)
        oci.verify(str(self.dest))
        (self.dest / 'current/rootfs/app/x').write_text('changed')
        with self.assertRaises(oci.Refused):
            oci.verify(str(self.dest))
        (self.dest / 'current/rootfs/app/x').write_text('one')
        (self.dest / 'current/rootfs/app/added').write_text('new')
        with self.assertRaises(oci.Refused):
            oci.verify(str(self.dest))

    def test_verify_lets_through_the_mount_points_systemd_makes_and_nothing_else(self):
        # An image with etc/ and run/, as every real one has; systemd makes only the leaves.
        self.unpack(DIGEST, files=(('app/x', 'one'), ('etc/os-release', 'x'), ('run/.keep', '')))
        root = self.dest / 'current/rootfs'
        (root / 'app/data').mkdir()
        (root / 'etc/resolv.conf').write_text('')
        (root / 'run/systemd/incoming').mkdir(parents=True)
        oci.verify(str(self.dest))
        (root / 'etc/passwd').write_text('root::0:0::/:/bin/sh')
        with self.assertRaises(oci.Refused):
            oci.verify(str(self.dest))

    def test_a_damaged_tree_of_the_same_digest_is_unpacked_again(self):
        self.unpack(DIGEST)
        damaged = os.path.realpath(self.dest / 'current')
        (self.dest / 'current/rootfs/app/x').write_text('damaged')
        fetched = []
        def fetch(ref, digest):
            fetched.append(digest)
            return self.fetch(CONF, (('app/x', 'one'),))(ref, digest)
        out = io.StringIO()
        from contextlib import redirect_stdout, redirect_stderr
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            oci.unpack('registry.invalid/img', DIGEST, str(self.dest), expect=EXPECT, fetch=fetch)
        self.assertEqual(fetched, [DIGEST])
        self.assertTrue(out.getvalue().startswith('unpacked'))
        self.assertNotEqual(os.path.realpath(self.dest / 'current'), damaged)
        self.assertEqual((self.dest / 'current/rootfs/app/x').read_text(), 'one')
        oci.verify(str(self.dest))
        # The damaged tree is the one it replaced: kept until the next unpack, as any other.
        self.assertTrue(Path(damaged).exists())
        # And now it is unchanged again.
        out = io.StringIO()
        with redirect_stdout(out):
            oci.unpack('registry.invalid/img', DIGEST, str(self.dest), expect=EXPECT, fetch=lambda *a: self.fail('fetched'))
        self.assertEqual(out.getvalue().strip(), 'unchanged')

    def test_the_first_layout_stays_until_a_new_tree_is_current(self):
        self.dest.mkdir()
        (self.dest / 'rootfs/app').mkdir(parents=True)
        (self.dest / 'rootfs/app/x').write_text('old')
        (self.dest / 'digest').write_text(DIGEST + '\n')
        def broken(ref, digest):
            raise OSError('registry down')
        with self.assertRaises(OSError):
            oci.unpack('registry.invalid/img', DIGEST2, str(self.dest), expect=EXPECT, fetch=broken)
        self.assertEqual((self.dest / 'rootfs/app/x').read_text(), 'old')
        self.unpack(DIGEST2)
        self.assertFalse((self.dest / 'rootfs').exists())
        self.assertFalse((self.dest / 'digest').exists())

    def test_verify_takes_a_tree_by_its_own_path(self):
        # The unit names the tree (systemd does not take a RootDirectory= through a link).
        self.unpack(DIGEST)
        tree = os.path.realpath(self.dest / 'current')
        oci.verify(tree)
        Path(tree, 'rootfs/app/x').unlink()
        with self.assertRaises(oci.Refused):
            oci.verify(tree)


class TheTokenRealm(unittest.TestCase):
    def challenge(self, header):
        import urllib.error
        from unittest import mock
        err = urllib.error.HTTPError('https://r.invalid/v2/', 401, 'no', {'WWW-Authenticate': header}, None)
        with mock.patch.object(oci.urllib.request, 'urlopen', side_effect=[err]):
            return oci.token_for('r.invalid', 'img')

    def test_a_realm_that_is_not_https_is_refused(self):
        for realm in ('http://r.invalid/token', 'file:///etc/passwd', 'ftp://r.invalid/t'):
            with self.assertRaises(oci.Refused):
                self.challenge(f'Bearer realm="{realm}",service="r.invalid"')

    def test_a_login_other_than_bearer_is_refused(self):
        with self.assertRaises(oci.Refused):
            self.challenge('Basic realm="r"')


if __name__ == '__main__':
    unittest.main()
