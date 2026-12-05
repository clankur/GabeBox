from contextlib import redirect_stderr, redirect_stdout
import errno
import hashlib
import io
import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from tools import xbox_deploy as cli, xbox_diagnostics as diagnostics
from tools.device_portal import CertificateChanged


APP = {'PackageFullName': 'XboxPortabilityProbe.ChildProcess.SteamCore_1.2.3.4_x64__example'}
EPOCH_MS = 1_700_000_000_000
APP_ID = 42
OLD_BROWSER = '11111111-1111-1111-1111-111111111111'
NEW_BROWSER = '22222222-2222-2222-2222-222222222222'
MAILBOX = 'sdl-host-24-9821.bin'
RENDER_FIELDS = f'steam_launch_sdl_run=2274\r\nsteam_sdl_mailbox={MAILBOX}\r\nsteam_sdl_host_frame=presented\r\n'
VERIFIED_STAGE = 'steam_shadow_stage=verified-local-copy\r\n'
LIVE_STAGE = 'SteamWin32Trial (38)'
LIVE_TRACE = (diagnostics.TEMP + '\\' + LIVE_STAGE, 'loader-trace.txt')


class PortalError(ValueError):
    def __init__(self, status):
        self.status = status


def probe(launch=None, app_id=APP_ID, *, run=EPOCH_MS, extra=''):
    report = f'run_id={run}\r\naccount_token=do-not-save\r\n'
    if launch is not None:
        report += f'steam_launch_run_id={launch}\r\nsteam_launch_app_id={app_id}\r\n'
    return (report + extra).encode()


def browser(run, status='gamepad-ready'):
    return (f'run_id={run}\r\nstatus={status}\r\nowned_games_served=33\r\nstartup_elapsed_ms=shell_gamepad_ready:42\r\n'
            'startup_movie_page=played\r\n'
            'renderer_error=https://example.invalid/do-not-save\r\n').encode()


def frame(launch, magic=0x31444846):
    return (diagnostics.HEADER.pack(magic, 2, 10_000_000, diagnostics.FILETIME_EPOCH + launch * 10_000, 12)
            + diagnostics.PRESENT.pack(120, 42, 1, 2))


def flash_probe(launch):
    from tools import flash_probe as probe
    return (probe.HEADER.pack(probe.MAGIC, 1, 10_000_000, diagnostics.FILETIME_EPOCH + launch * 10_000, 12, 16, 32, 235, 0)
            + probe.RECORD.pack(120, 42, 2, 0, 0, 40 * 256, 0, 512, 30, 50, 7))


def stage(name, created_ms):
    return {'Name': name, 'DateCreated': diagnostics.FILETIME_EPOCH + created_ms * 10_000}


def bmp(width=2, height=-1, bits=32):
    pixels = b'\x00' * (((width * bits + 31) // 32 * 4) * abs(height))
    return (struct.pack('<2sIHHI', b'BM', 54 + len(pixels), 0, 0, 54)
            + struct.pack('<IiiHHIIiiII', 40, width, height, 1, bits, 0, len(pixels), 0, 0, 0, 0)
            + pixels)


def gpu_mailbox(generation=2, width=1920, sequence=25, format_code=28):
    raw = bytearray(diagnostics.GPU_MAILBOX_SIZE)
    diagnostics.GPU_HEADER.pack_into(raw, 0, diagnostics.GPU_MAGIC, generation, width, 1080, format_code, 0)
    raw[32:43] = b'do-not-save'
    diagnostics.GPU_STATUS.pack_into(raw, diagnostics.GPU_STATUS_OFFSET, sequence, sequence - 1, generation, 1)
    return bytes(raw)


def options(**overrides):
    args = dict(version='1.2.3.4', startup=False, app_id=APP_ID, run_id=None, image_name=None, timeout=8,
                frame_seconds=0, output=None, bootstrap_frame=False, require_checkpoint=[],
                fail_on_checkpoint=[], watch_checkpoint=[], checkpoint_timeout=2, checkpoint_timeouts=[], keyboard=False)
    args.update(overrides)
    return SimpleNamespace(**args)


class Fixture:
    def __init__(self, snapshots, stages=()):
        self.snapshots = snapshots
        self.stages = stages
        self.now = 0
        self.reads = []

    @property
    def step(self):
        return min(int(self.now), len(self.snapshots) - 1)

    def read(self, _, app, folder, name, limit):
        assert app == APP
        self.reads.append((folder, name, limit))
        raw = self.snapshots[self.step].get((folder, name), self.snapshots[self.step].get(name, b''))
        if isinstance(raw, PortalError):
            raise raw
        return raw[:limit]

    def request(self, method, path, **kwargs):
        assert method == 'GET'
        if path.startswith('/api/filesystem/apps/files?'):
            query = parse_qs(urlsplit(path).query)
            assert query['path'] == [diagnostics.TEMP]
            assert query['packagefullname'] == [APP['PackageFullName']]
            items = self.stages[min(self.step, len(self.stages) - 1)] if self.stages else []
            return 200, json.dumps({'Items': items}).encode()
        raise AssertionError(path)

    def pause(self, seconds):
        self.now += seconds

    def observe(self, args):
        return diagnostics.observe(args, self, APP, self.read, lambda raw: raw.decode(), PortalError,
                                   clock=lambda: self.now, wall_clock=lambda: EPOCH_MS / 1000, pause=self.pause)

    def inspect_render(self, args):
        return diagnostics.collect_render_state(args, self, APP, self.read, lambda raw: raw.decode(), PortalError)

    def inspect_loader(self, args):
        return diagnostics.collect_live_loader(args, self, APP, self.read, lambda raw: raw.decode(), PortalError)


class ObserverTests(unittest.TestCase):
    def test_source_diagnostics_include_build_and_relative_fingerprint_path(self):
        report = {'steam_source_check': 'file-mismatch', 'steam_source_build': '23986256',
                  'steam_source_file': 'asset_archive/toc'}
        self.assertEqual(diagnostics.game_snapshot(report, {}, {}, APP_ID)['probe'], report)
        for path in ('../toc', 'D:/private/toc', '/private/toc'):
            report['steam_source_file'] = path
            self.assertNotIn('steam_source_file', diagnostics.game_snapshot(report, {}, {}, APP_ID)['probe'])

    def test_game_snapshot_keeps_webview_recovery_and_chord_counters(self):
        browser = {
            'status': 'game-restored',
            'game_frame_latest_sample': f'appid={APP_ID} visible=1 native_menu_chords=1 native_menu_chords_ignored=2 '
                                        'native_menu_chords_expired=0 native_menu_requests=1 native_input_active=1 '
                                        'native_input_paused=0 native_key_events=14 native_focus_restores=1',
            'webview_recovery_2': f'game-restored appid={APP_ID}',
            'webview_recovery_11': f'game-input-resume-failed appid={APP_ID} reason=input-background',
            'webview_recovery_12': f'game-input-resume-failed appid={APP_ID} reason=Input_Background',
            'webview_recovery_10': f'game-overlay-unavailable appid={APP_ID}',
            'webview_recovery_13': f'game-exited-before-adopt appid={APP_ID}',
            'webview_recovery_1': f'game-webview-lost appid={APP_ID} covered=1 '
                                  'cause=process-error:owner:2:unresponsive:259:none',
            'webview_recovery_3': 'game-restored appid=1 account=76561198000000001',
            'webview_recovery_x': f'game-restored appid={APP_ID}',
        }
        web = diagnostics.game_snapshot({}, browser, {}, APP_ID)['webview']
        self.assertEqual(web['webview_recovery'], [
            f'game-webview-lost appid={APP_ID} covered=1 cause=process-error:owner:2:unresponsive:259:none',
            f'game-restored appid={APP_ID}', f'game-overlay-unavailable appid={APP_ID}',
            f'game-input-resume-failed appid={APP_ID} reason=input-background',
            f'game-exited-before-adopt appid={APP_ID}'])
        self.assertEqual(web['game_frame_latest_sample'], {
            'visible': '1', 'native_menu_chords': '1', 'native_menu_chords_ignored': '2',
            'native_menu_chords_expired': '0', 'native_menu_requests': '1', 'native_input_active': '1',
            'native_input_paused': '0', 'native_key_events': '14', 'native_focus_restores': '1'})
        self.assertNotIn('webview_recovery', diagnostics.game_snapshot({}, {}, {}, APP_ID)['webview'])

    def test_startup_requires_fresh_native_and_browser_runs_and_filters_fields(self):
        fixture = Fixture([
            {diagnostics.PROBE_REPORT: probe(), diagnostics.WEBVIEW_REPORT: browser(OLD_BROWSER)},
            {diagnostics.PROBE_REPORT: probe(run=EPOCH_MS + 1), diagnostics.WEBVIEW_REPORT: browser(OLD_BROWSER)},
            {diagnostics.PROBE_REPORT: PortalError(409), diagnostics.WEBVIEW_REPORT: browser(NEW_BROWSER)},
            {diagnostics.PROBE_REPORT: probe(run=EPOCH_MS + 1, extra='steam_native_startup_title_metadata_ms=136\r\n'
                                            'steam_library_pending_metadata=14\r\n'),
             diagnostics.WEBVIEW_REPORT: browser(NEW_BROWSER)},
        ])
        result = fixture.observe(options(startup=True, app_id=None))
        self.assertEqual(fixture.now, 3)
        self.assertEqual(result['outcome'], 'gamepad-ready')
        self.assertEqual(result['run_id'], EPOCH_MS + 1)
        self.assertEqual(result['probe'], {'steam_native_startup_title_metadata_ms': '136',
                                          'steam_library_pending_metadata': '14'})
        self.assertNotIn('do-not-save', json.dumps(result))
        self.assertEqual(result['webview']['owned_games_served'], '33')
        self.assertEqual(result['webview']['startup_elapsed_ms'], 'shell_gamepad_ready:42')
        self.assertEqual(result['webview']['startup_movie_page'], 'played')

    def test_game_matches_appid_retries_transient_report_and_collects_new_run_artifacts(self):
        launch = EPOCH_MS + 2
        exit_file = f'steam-win32-shadow-{APP_ID}-exit-2274.txt'
        unity_file = f'steam-unity-{APP_ID}-2274.log'
        temp_folder = diagnostics.TEMP + '\\SteamWin32Trial (2)'
        stable = ('steam_shadow_stage=verified-local-copy\r\nsteam_launch_sdl_run=2274\r\n'
                  f'steam_shadow_exit_report={exit_file}\r\nsteam_shadow_unity_log={unity_file}\r\n')
        fixture = Fixture([
            {diagnostics.PROBE_REPORT: probe(EPOCH_MS), 'fhd-present-times.bin': frame(EPOCH_MS)},
            {diagnostics.PROBE_REPORT: probe(EPOCH_MS + 1, APP_ID + 1)},
            {diagnostics.PROBE_REPORT: probe(launch, extra=stable + 'steam_launch_phase=child-created\r\n'),
             exit_file: PortalError(409), (temp_folder, 'loader-trace.txt'):
                 b'load example.dll ok source=package\r\nasset C:\\private-secret\r\n'},
            {diagnostics.PROBE_REPORT: PortalError(404)},
            {diagnostics.PROBE_REPORT: probe(launch, extra=stable + 'steam_sdl_host_frame=presented\r\n'),
             exit_file: b'steam_shadow_child_status=exited\r\nsteam_shadow_child_exit_u32=1\r\n'
                        b'steam_shadow_loader=dxgi native-present-interval result=0x00000000\r\n',
             'sdl-startup-2274.txt': b'sdl_gpu_interop=published\r\npath=C:\\private-secret\r\n',
             'sdl-startup-2274.bmp': bmp(),
             unity_file: b'Forcing GfxDevice: Direct3D 11\r\n'
                         b'    Version:  Direct3D 11.0 [level 11.0]\r\n'
                         b'path=C:\\private-secret\r\n'
                         b'Trying to allocate: 32722834112B with 16 alignment. MemoryLabel: TempOverflow\r\n',
             diagnostics.WEBVIEW_PROCESS_LOG:
                 b'webview2 environment env=1 utc=2026-11-26T04:00:01.250Z tick_ms=900 arguments=package-file '
                 b'switches=--disable-component-update,--disable-gpu-process-for-dx12-info-collection\r\n'
                 b'webview2 processes env=1 utc=2026-11-26T04:00:02.000Z tick_ms=1650 count=2 '
                 b'added=browser:40,renderer:41 removed=-\r\n'
                 b'webview2 processes env=1 utc=2026-11-26T04:01:44.461Z tick_ms=104111 count=3 '
                 b'added=utility:52 removed=-\r\n'
                 b'webview2 processes env=1 path=C:\\private-secret\r\n'
                 b'webview2 processes env=1 utc=2026-11-26T04:01:47.000Z tick_ms=106650 error=0x80004005\r\n',
             'fhd-present-times.bin': frame(launch),
             'fhd-flash-probe.bin': flash_probe(launch) + b'partial'},
        ], stages=[
            [{'Name': 'SteamWin32Trial', 'DateCreated': 1}],
            [],
            [{'Name': 'SteamWin32Trial (2)', 'DateCreated': 2}],
            [], [],
        ])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'observation'
            result = fixture.observe(options(output=output, bootstrap_frame=True))
            self.assertEqual(result['run_id'], launch)
            self.assertEqual(result['outcome'], 'game-exited')
            self.assertEqual(result['probe']['steam_shadow_child_exit_u32'], '1')
            self.assertEqual((output / 'sdl-startup.txt').read_text(), 'sdl_gpu_interop=published\n')
            self.assertEqual((output / 'loader-trace.txt').read_text(), 'load example.dll ok source=package\n'
                             'dxgi native-present-interval result=0x00000000\n')
            self.assertEqual((output / 'unity-startup.txt').read_text(), 'Forcing GfxDevice: Direct3D 11\n'
                             'Version:  Direct3D 11.0 [level 11.0]\n'
                             'Trying to allocate: 32722834112B with 16 alignment. MemoryLabel: TempOverflow\n')
            self.assertEqual((output / 'fhd-present-times.bin').read_bytes(), frame(launch))
            self.assertEqual((output / 'fhd-flash-probe.bin').read_bytes(), flash_probe(launch))
            self.assertEqual((output / 'bootstrap.bmp').read_bytes(), bmp())
            self.assertEqual((output / 'webview2-processes.txt').read_text(), (
                'webview2 environment env=1 utc=2026-11-26T04:00:01.250Z tick_ms=900 arguments=package-file '
                'switches=--disable-component-update,--disable-gpu-process-for-dx12-info-collection\n'
                'webview2 processes env=1 utc=2026-11-26T04:00:02.000Z tick_ms=1650 count=2 '
                'added=browser:40,renderer:41 removed=-\n'
                'webview2 processes env=1 utc=2026-11-26T04:01:44.461Z tick_ms=104111 count=3 '
                'added=utility:52 removed=-\n'
                'webview2 processes env=1 utc=2026-11-26T04:01:47.000Z tick_ms=106650 error=0x80004005\n'))
            self.assertEqual(json.loads((output / 'observation.json').read_text()), result)
            self.assertNotIn('do-not-save', json.dumps(result))

    def test_loader_trace_preserves_late_fault_after_repeated_exports(self):
        report = ('steam_shadow_loader=export GetLogicalProcessorInformation ok\r\n' * 140 +
                  'steam_shadow_loader=fault breakpoint module=crs-client.dll rva=0x000187A9\r\n')
        self.assertEqual(diagnostics.embedded_loader_lines(report), [
            'export GetLogicalProcessorInformation ok',
            'fault breakpoint module=crs-client.dll rva=0x000187A9',
        ])

    def test_game_observation_keeps_late_records_from_large_live_trace(self):
        launch = EPOCH_MS + 1
        fault = b'fault access-violation module=game.exe rva=0x00123456 read near-null\r\n'
        ordinary = b''.join(f'export library-checkpoint-{index:05d} ok source=package\r\n'.encode()
                            for index in range(700))
        self.assertGreater(len(ordinary), diagnostics.TRACE_LIMIT)
        trace = fault + ordinary + fault + b'fault access-violation incomplete'
        fixture = Fixture([
            {diagnostics.PROBE_REPORT: probe()},
            {diagnostics.PROBE_REPORT: probe(launch, extra=VERIFIED_STAGE + RENDER_FIELDS), LIVE_TRACE: trace},
        ], stages=[[], [stage(LIVE_STAGE, launch)]])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'observation'
            result = fixture.observe(options(output=output))
            self.assertEqual(result['outcome'], 'frame-observed')
            saved = (output / 'loader-trace.txt').read_text().splitlines()
            self.assertEqual(len(saved), 128)
            self.assertEqual(saved[-1], fault.decode().strip())
            self.assertFalse(any('incomplete' in line for line in saved))
            self.assertIn((*LIVE_TRACE, diagnostics.LIVE_LOADER_LIMIT + 1), fixture.reads)

    def test_under_checkpoint_contract_repeating_frames_do_not_extend_the_deadline(self):
        launch = EPOCH_MS + 1
        boot, ready = 'asset startup-phase=boot', 'asset startup-phase=menu'
        report = probe(launch, extra=VERIFIED_STAGE + RENDER_FIELDS)
        first = boot.encode() + b' detail=0x1\r\n'
        fixture = Fixture([
            {diagnostics.PROBE_REPORT: probe()},
            {diagnostics.PROBE_REPORT: report, LIVE_TRACE: first},
            {diagnostics.PROBE_REPORT: report, LIVE_TRACE: first + first},
            {diagnostics.PROBE_REPORT: report, LIVE_TRACE: first + first + ready.encode()},
        ], stages=[[], [stage(LIVE_STAGE, launch)]])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'observation'
            result = fixture.observe(options(output=output, require_checkpoint=[boot, ready]))
            self.assertEqual(fixture.now, 3)
            self.assertEqual(result['outcome'], 'checkpoint-stalled')
            self.assertEqual(result['checkpoints'], {'reached': [boot], 'waiting_for': ready,
                                                    'records': [boot + ' detail=0x1'], 'source': 'live-loader',
                                                    'waiting_for_timeout_seconds': 2})
            self.assertIn('loader-trace.txt', result['artifacts'])

    def test_stage_deadline_and_latest_watched_field_identify_the_stall(self):
        launch = EPOCH_MS + 1
        gpu = 'dxgi gpu-frame-submitted'
        zone = 'asset menu-zone-flags=*'
        ready = zone + ' detail=0x3'
        first = 'asset menu-zone-flags=0x400 detail=0x0'
        latest = 'asset menu-zone-flags=0x402 detail=0x1'
        not_ready = 'asset menu-zone-flags=0x402 detail=0x30'
        report = probe(launch, extra=VERIFIED_STAGE + RENDER_FIELDS)
        fixture = Fixture([
            {diagnostics.PROBE_REPORT: report},
            {diagnostics.PROBE_REPORT: report},
            {diagnostics.PROBE_REPORT: report, LIVE_TRACE: f'{gpu}\r\n{first}\r\n'.encode()},
            {diagnostics.PROBE_REPORT: report, LIVE_TRACE: f'{gpu}\r\n{first}\r\n{not_ready}\r\n{latest}\r\n'.encode()},
        ], stages=[[stage(LIVE_STAGE, launch)]])
        result = fixture.observe(options(run_id=launch, require_checkpoint=[gpu, ready], checkpoint_timeouts=[5, 1],
                                         watch_checkpoint=[zone, 'asset never-emitted']))
        self.assertEqual(fixture.now, 3)
        self.assertEqual(result['outcome'], 'checkpoint-stalled')
        checks = result['checkpoints']
        self.assertEqual(checks['waiting_for'], ready)
        self.assertEqual(checks['waiting_for_timeout_seconds'], 1)
        self.assertEqual(checks['watched'], {zone: {'record': latest, 'source': 'live-loader'},
                                            'asset never-emitted': None})

    def test_checkpoint_value_wildcard_matches_one_nonempty_field(self):
        pattern = 'asset menu-zone-flags=* detail=0x3'
        self.assertTrue(diagnostics.valid_checkpoint_pattern(pattern))
        self.assertFalse(diagnostics.valid_checkpoint_pattern('asset menu-*=0x3'))
        self.assertFalse(diagnostics.valid_checkpoint_pattern('asset menu-zone-flags=**'))
        self.assertTrue(diagnostics.checkpoint_matches('asset menu-zone-flags=0xC02 detail=0x3 extra=1', pattern))
        self.assertFalse(diagnostics.checkpoint_matches('asset menu-zone-flags= detail=0x3', pattern))
        self.assertFalse(diagnostics.checkpoint_matches('asset menu-zone-flags=0xC02 extra=1 detail=0x3', pattern))

    def test_checkpoint_received_after_its_deadline_does_not_pass(self):
        launch = EPOCH_MS + 1
        gpu, ready = 'dxgi gpu-frame-submitted', 'asset menu-zone-ready'
        report = probe(launch, extra=VERIFIED_STAGE + RENDER_FIELDS)

        class SlowTrace(Fixture):
            def read(self, portal, app, folder, name, limit):
                raw = super().read(portal, app, folder, name, limit)
                if (folder, name) == LIVE_TRACE and self.step == 1:
                    self.now += 3
                return raw

        fixture = SlowTrace([
            {diagnostics.PROBE_REPORT: report, LIVE_TRACE: f'{gpu}\r\n'.encode()},
            {diagnostics.PROBE_REPORT: report, LIVE_TRACE: f'{gpu}\r\n{ready}\r\n'.encode()},
        ], stages=[[stage(LIVE_STAGE, launch)]])
        result = fixture.observe(options(run_id=launch, require_checkpoint=[gpu, ready]))
        self.assertEqual(result['outcome'], 'checkpoint-stalled')
        self.assertEqual(result['checkpoints']['reached'], [gpu])

    def test_attached_checkpoint_contract_requires_order_and_resets_budget_on_progress(self):
        launch = EPOCH_MS + 1
        boot, gpu, menu = 'asset startup-phase=boot', 'asset startup-phase=gpu', 'asset startup-phase=menu'
        report = probe(launch, extra=VERIFIED_STAGE + RENDER_FIELDS)
        records = [line.encode() + b'\r\n' for line in (boot, gpu, menu)]
        fixture = Fixture([
            {diagnostics.PROBE_REPORT: report, LIVE_TRACE: records[2] + records[0]},
            {diagnostics.PROBE_REPORT: report, LIVE_TRACE: records[2] + records[0] + records[1]},
            {diagnostics.PROBE_REPORT: report, LIVE_TRACE: records[2] + b''.join(records)},
        ], stages=[[stage(LIVE_STAGE, launch)]])
        result = fixture.observe(options(run_id=launch, require_checkpoint=[boot, gpu, menu]))
        self.assertEqual(fixture.now, 2)
        self.assertEqual(result['outcome'], 'checkpoints-observed')
        self.assertEqual(result['checkpoints']['reached'], [boot, gpu, menu])

    def test_checkpoint_failure_captures_the_record_before_the_process_exits(self):
        launch = EPOCH_MS + 1
        gpu = 'dxgi gpu-frame-submitted'
        removed = 'dxgi gpu-frame-error result=0x887A0005'
        running = VERIFIED_STAGE + 'steam_shadow_child=created\r\n'
        fixture = Fixture([
            {diagnostics.PROBE_REPORT: probe()},
            {diagnostics.PROBE_REPORT: probe(launch, extra=running),
             LIVE_TRACE: (removed + '\r\n').encode()},
        ], stages=[[], [stage(LIVE_STAGE, launch)]])
        result = fixture.observe(options(require_checkpoint=[gpu], fail_on_checkpoint=[removed]))
        self.assertEqual(fixture.now, 1)
        self.assertEqual(result['outcome'], 'checkpoint-failed')
        self.assertEqual(result['checkpoints']['failure'], removed)

    def test_checkpoint_failure_is_reported_when_it_first_appears_in_the_child_exit_report(self):
        launch = EPOCH_MS + 1
        gpu = 'dxgi gpu-frame-submitted'
        removed = 'dxgi gpu-frame-error result=0x887A0005'
        exit_file = f'steam-win32-shadow-{APP_ID}-exit-2274.txt'
        running = probe(launch, extra=f'steam_shadow_exit_report={exit_file}\r\n')
        exited = f'steam_shadow_child_status=exited\r\nsteam_shadow_loader={removed}\r\n'.encode()
        fixture = Fixture([{diagnostics.PROBE_REPORT: running, exit_file: exited}])
        result = fixture.observe(options(run_id=launch, require_checkpoint=[gpu], fail_on_checkpoint=[removed]))
        self.assertEqual(result['outcome'], 'checkpoint-failed')
        self.assertEqual(result['checkpoints']['failure'], removed)
        self.assertEqual(result['checkpoints']['failure_source'], 'exit-report')

    def test_checkpoint_contract_does_not_read_an_ambiguous_staging_folder(self):
        launch = EPOCH_MS + 1
        gpu = 'dxgi gpu-frame-submitted'
        fixture = Fixture([{
            diagnostics.PROBE_REPORT: probe(launch, extra=VERIFIED_STAGE + RENDER_FIELDS),
            LIVE_TRACE: (gpu + '\r\n').encode(),
        }], stages=[[stage(LIVE_STAGE, launch), stage('SteamWin32Trial (39)', launch + 1)]])
        result = fixture.observe(options(run_id=launch, require_checkpoint=[gpu]))
        self.assertEqual(result['outcome'], 'checkpoint-stalled')
        self.assertEqual(result['checkpoints']['source'], 'unavailable')
        self.assertNotIn((*LIVE_TRACE, diagnostics.LIVE_LOADER_LIMIT + 1), fixture.reads)

    def test_checkpoint_contract_rechecks_the_unique_staging_folder_after_read(self):
        launch = EPOCH_MS + 1
        gpu = 'dxgi gpu-frame-submitted'

        class StageRace(Fixture):
            def read(self, portal, app, folder, name, limit):
                raw = super().read(portal, app, folder, name, limit)
                if (folder, name) == LIVE_TRACE and len(self.stages[0]) == 1:
                    self.stages[0].append(stage('SteamWin32Trial (39)', launch + 1))
                return raw

        fixture = StageRace([{
            diagnostics.PROBE_REPORT: probe(launch, extra=VERIFIED_STAGE + RENDER_FIELDS),
            LIVE_TRACE: (gpu + '\r\n').encode(),
        }], stages=[[stage(LIVE_STAGE, launch)]])
        result = fixture.observe(options(run_id=launch, require_checkpoint=[gpu]))
        self.assertEqual(result['outcome'], 'checkpoint-stalled')
        self.assertEqual(result['checkpoints']['records'], [])
        self.assertIn((*LIVE_TRACE, diagnostics.LIVE_LOADER_LIMIT + 1), fixture.reads)

    def test_game_observation_waits_for_the_named_exit_report_to_append_its_trace(self):
        launch = EPOCH_MS + 1
        exit_file = f'steam-win32-shadow-{APP_ID}-exit-2274.txt'
        running = probe(launch, extra=f'steam_shadow_exit_report={exit_file}\r\n')
        exited = b'steam_shadow_child_status=exited\r\nsteam_shadow_child_exit_u32=1\r\n'
        fault = b'fault access-violation module=game.exe rva=0x00123456 read near-null'
        terminal = exited + b'steam_shadow_loader=' + fault + b'\r\nsteam_shadow_loader_trace=collected\r\n'
        fixture = Fixture([
            {diagnostics.PROBE_REPORT: running, exit_file: exited},
            {diagnostics.PROBE_REPORT: running, exit_file: PortalError(409)},
            {diagnostics.PROBE_REPORT: running, exit_file: terminal},
        ])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'observation'
            result = fixture.observe(options(run_id=launch, output=output))
            self.assertEqual(result['outcome'], 'game-exited')
            self.assertEqual(result['probe']['steam_shadow_child_exit_u32'], '1')
            self.assertEqual(fixture.now, 2)
            self.assertEqual((output / 'loader-trace.txt').read_bytes(), fault + b'\n')

    def test_game_observation_exit_trace_wait_respects_the_existing_deadline(self):
        launch = EPOCH_MS + 1
        exit_file = f'steam-win32-shadow-{APP_ID}-exit-2274.txt'
        fixture = Fixture([{
            diagnostics.PROBE_REPORT: probe(launch, extra=f'steam_shadow_exit_report={exit_file}\r\n'),
            exit_file: b'steam_shadow_child_status=exited\r\nsteam_shadow_child_exit_u32=1\r\n',
        }])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'observation'
            result = fixture.observe(options(run_id=launch, timeout=1, output=output))
            self.assertEqual(result['outcome'], 'game-exited')
            self.assertEqual(fixture.now, 1)
            self.assertFalse((output / 'loader-trace.txt').exists())

    def test_attach_keeps_last_checkpoint_but_rejects_stale_or_incomplete_trace(self):
        launch = EPOCH_MS + 1
        for bad_trace in (frame(launch - 1), frame(launch, magic=0), frame(launch)[:-2]):
            with self.subTest(bad_trace=bad_trace):
                fixture = Fixture([
                    {diagnostics.PROBE_REPORT: probe(launch, extra='steam_launch_phase=child-created\r\n'
                                                      'steam_shadow_exit_report=..\\unrelated.txt\r\n'
                                                      'steam_shadow_unity_log=..\\unrelated.log\r\n'),
                     'fhd-present-times.bin': bad_trace},
                    {diagnostics.PROBE_REPORT: PortalError(409), 'fhd-present-times.bin': bad_trace},
                ])
                with tempfile.TemporaryDirectory() as directory:
                    output = Path(directory) / 'result'
                    result = fixture.observe(options(run_id=launch, timeout=2, output=output))
                    self.assertEqual(result['run_id'], launch)
                    self.assertEqual(result['outcome'], 'observation-timeout')
                    self.assertEqual(result['probe']['steam_launch_phase'], 'child-created')
                    self.assertTrue((output / 'observation.json').is_file())
                    self.assertFalse((output / 'fhd-present-times.bin').exists())
                    self.assertTrue(all('unrelated' not in name for _, name, _ in fixture.reads))

    def test_unmatched_or_oversized_reports_do_not_become_observations(self):
        fake = Fixture([
            {},
            {diagnostics.PROBE_REPORT: b'x' * diagnostics.REPORT_LIMIT + b'\n',
             diagnostics.WEBVIEW_REPORT: browser(OLD_BROWSER)},
            {diagnostics.PROBE_REPORT: probe(run=EPOCH_MS - 60_000),
             diagnostics.WEBVIEW_REPORT: browser(NEW_BROWSER)},
        ])
        result = fake.observe(options(startup=True, app_id=None, timeout=4))
        self.assertEqual(result['outcome'], 'observation-timeout')
        self.assertNotIn('run_id', result)

    def test_fixed_frame_file_is_discarded_when_a_new_launch_starts_during_collection(self):
        launch = EPOCH_MS + 1

        class LaunchChangesDuringRead(Fixture):
            def read(self, portal, app, folder, name, limit):
                raw = super().read(portal, app, folder, name, limit)
                if name == 'fhd-present-times.bin':
                    self.snapshots[self.step][diagnostics.PROBE_REPORT] = probe(launch + 1, APP_ID + 1)
                return raw

        fixture = LaunchChangesDuringRead([
            {diagnostics.PROBE_REPORT: probe(launch, extra='steam_sdl_host_frame=presented\r\n'),
             'fhd-present-times.bin': frame(launch + 1)},
        ])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'observation'
            result = fixture.observe(options(run_id=launch, output=output))
            self.assertEqual(result['outcome'], 'frame-observed')
            self.assertEqual(result['run_id'], launch)
            self.assertFalse((output / 'fhd-present-times.bin').exists())

    def test_attach_to_a_superseded_run_returns_immediately(self):
        launch = EPOCH_MS + 1
        fixture = Fixture([{diagnostics.PROBE_REPORT: probe(launch + 1, APP_ID + 1)}])
        result = fixture.observe(options(run_id=launch))
        self.assertEqual(fixture.now, 0)
        self.assertEqual(result['outcome'], 'launch-superseded')
        self.assertEqual(result['requested_run_id'], launch)
        self.assertNotIn('run_id', result)

    def test_render_inspection_records_gpu_metadata_and_only_complete_captures(self):
        launch = EPOCH_MS + 1
        fixture = Fixture([{
            diagnostics.PROBE_REPORT: probe(launch, extra=RENDER_FIELDS),
            MAILBOX + '.gpu': gpu_mailbox(),
            'sdl-startup-2274.bmp': bmp(bits=24),
            'sdl-startup-2274-late.bmp': bmp()[:-1],
            'sdl-startup-2274-requested.bmp': bmp(),
            'sdl-startup-2274.txt': (b'win32_virtual_activation=active\r\nwin32_window=path/to/private\r\n'
                                     b'win32_window=part'),
        }])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'render'
            result = fixture.inspect_render(options(run_id=launch, output=output))
            self.assertEqual(result['app_id'], APP_ID)
            self.assertEqual(result['run_id'], launch)
            self.assertEqual(result['gpu_mailbox'], {
                'state': 'published', 'width': 1920, 'height': 1080, 'dxgi_format': 28, 'flip_y': False,
                'generation': 2, 'accepted_generation': 2, 'gpu_exchange_active': True, 'producer_sequence': 25,
            })
            self.assertEqual(result['screenshots'], {
                'bootstrap.bmp': {'state': 'captured', 'width': 2, 'height': 1},
                'bootstrap-late.bmp': {'state': 'invalid'},
                'requested.bmp': {'state': 'captured', 'width': 2, 'height': 1},
            })
            self.assertEqual((output / 'bootstrap.bmp').read_bytes(), bmp(bits=24))
            self.assertFalse((output / 'bootstrap-late.bmp').exists())
            self.assertEqual((output / 'requested.bmp').read_bytes(), bmp())
            self.assertEqual((output / 'sdl-startup.txt').read_text(), 'win32_virtual_activation=active\n')
            self.assertEqual(json.loads((output / 'observation.json').read_text()), result)
            self.assertNotIn('do-not-save', json.dumps(result))
            self.assertNotIn(MAILBOX, json.dumps(result))

    def test_render_inspection_rejects_a_different_launch_before_reading_artifacts(self):
        for report in (probe(EPOCH_MS, extra=RENDER_FIELDS), probe(EPOCH_MS + 1, APP_ID + 1, extra=RENDER_FIELDS)):
            fixture = Fixture([{diagnostics.PROBE_REPORT: report}])
            with self.assertRaisesRegex(ValueError, 'does not match'):
                fixture.inspect_render(options(run_id=EPOCH_MS + 1))
            self.assertEqual(fixture.reads, [(diagnostics.LOCAL, diagnostics.PROBE_REPORT, diagnostics.REPORT_LIMIT + 1)])

    def test_render_inspection_discards_artifacts_when_the_launch_changes_during_read(self):
        launch = EPOCH_MS + 1

        class LaunchChangesDuringRead(Fixture):
            def read(self, portal, app, folder, name, limit):
                data = super().read(portal, app, folder, name, limit)
                if name == 'sdl-startup-2274-late.bmp':
                    self.snapshots[0][diagnostics.PROBE_REPORT] = probe(launch + 1)
                return data

        fixture = LaunchChangesDuringRead([{
            diagnostics.PROBE_REPORT: probe(launch, extra=RENDER_FIELDS),
            'sdl-startup-2274-late.bmp': bmp(),
        }])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'render'
            with self.assertRaisesRegex(ValueError, 'launch changed'):
                fixture.inspect_render(options(run_id=launch, output=output))
            self.assertFalse(output.exists())

    def test_render_inspection_detects_torn_gpu_generations_without_requesting_screenshots(self):
        launch = EPOCH_MS + 1

        class GPUChangesDuringRead(Fixture):
            def read(self, portal, app, folder, name, limit):
                data = super().read(portal, app, folder, name, limit)
                if name == MAILBOX + '.gpu':
                    self.snapshots[0][name] = gpu_mailbox(generation=4)
                return data

        fixture = GPUChangesDuringRead([{
            diagnostics.PROBE_REPORT: probe(launch, extra=RENDER_FIELDS),
            MAILBOX + '.gpu': gpu_mailbox(),
        }])
        result = fixture.inspect_render(options(run_id=launch))
        self.assertEqual(result['gpu_mailbox'], {'state': 'updating'})
        self.assertFalse(any(name.endswith('.bmp') for _, name, _ in fixture.reads))

    def test_render_inspection_ignores_invalid_mailbox_names_and_binary_layouts(self):
        launch = EPOCH_MS + 1
        fixture = Fixture([{
            diagnostics.PROBE_REPORT: probe(launch, extra='steam_sdl_mailbox=..\\account.txt\r\n'),
        }])
        self.assertEqual(fixture.inspect_render(options(run_id=launch))['gpu_mailbox'], {'state': 'invalid'})
        self.assertTrue(all(name == diagnostics.PROBE_REPORT for _, name, _ in fixture.reads))
        for bad in (gpu_mailbox()[:-1], gpu_mailbox() + b'x', gpu_mailbox(width=0), gpu_mailbox(format_code=0)):
            self.assertEqual(diagnostics.gpu_mailbox_snapshot(bad), {'state': 'invalid'})
        self.assertEqual(diagnostics.gpu_mailbox_snapshot(gpu_mailbox(generation=1)), {'state': 'updating'})
        self.assertEqual(diagnostics.gpu_mailbox_snapshot(gpu_mailbox(generation=0)), {'state': 'inactive'})

    def test_live_loader_inspection_preserves_repeated_events_from_the_verified_copy(self):
        launch = EPOCH_MS + 1
        past = [stage(f'SteamWin32Trial ({number})', launch - 1 - number) for number in range(1, 38)]
        sample = (b'dxgi gpu-memory local_used_mib=412 nonlocal_used_mib=0 budget_mib=672 native_budget_mib=4147 '
                  b'peak_mib=430 queries=7200 t_s=60 utc=20261126T015013Z')
        residency = (b'asset residency evict=1 makeresident=0 enqueue=2 evict_obj=128 evict_kib=65536 res_obj=130 '
                     b'res_kib=66560 restored=128 utc=20261126T015014Z')
        traced = (b'asset graphics-pso-before flags=0x00000040\r\n' * 2
                  + b'asset boot-wait-single timeout=0xFFFFFFFF enter\r\n'
                  + b'asset shell-request result=0x00000000\r\n'
                  + b'dxgi gpu-memory-budget install result=0x00000000 dedicated_mib=512 shared_mib=832 '
                    b'capacity_mib=1344 cap_mib=672 source=default\r\n'
                  + sample + b'\r\n'
                  + b'asset residency mode=pin source=package-file hooks=pending\r\n'
                  + residency + b'\r\n'
                  + b'asset steam-relay-override=InitRelayNetworkAccess\r\n'
                  + b'asset steam-relay=stubbed call=1 utc=20261126T015010.112Z\r\n'
                  + b'asset steam-run-callbacks us=118220 utc=20261126T015148.031Z\r\n')
        fixture = Fixture([{
            diagnostics.PROBE_REPORT: probe(launch, extra=VERIFIED_STAGE),
            LIVE_TRACE: traced + b'load C:\\Users\\private\\sample.dll\r\nasset boot-wait-split',
        }], stages=[[stage(LIVE_STAGE, launch + 882), *past]])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'loader'
            result = fixture.inspect_loader(options(run_id=launch, output=output))
            self.assertEqual(result['app_id'], APP_ID)
            self.assertEqual(result['run_id'], launch)
            self.assertEqual(result['loader_trace']['state'], 'observed')
            self.assertEqual(result['loader_trace']['records'], 11)
            self.assertEqual(result['loader_trace']['events']['steam']['count'], 3)
            self.assertEqual(result['loader_trace']['events']['steam']['latest'][-1],
                             'asset steam-run-callbacks us=118220 utc=20261126T015148.031Z')
            self.assertEqual(result['loader_trace']['diagnostics']['steam_callbacks'], {
                'calls_over_2ms': 1, 'total_ms': 118.22, 'max_ms': 118.22, 'event_limit_reached': False,
                'slowest': ['asset steam-run-callbacks us=118220 utc=20261126T015148.031Z']})
            self.assertNotIn('asset steam-run-callbacks us=118220 utc=20261126T015148.031Z',
                             result['loader_trace']['recent'])
            self.assertEqual(result['loader_trace']['events']['graphics-pso-before']['count'], 2)
            self.assertEqual(result['loader_trace']['events']['boot-wait']['count'], 1)
            self.assertEqual(result['loader_trace']['events']['shell-request']['latest'],
                             ['asset shell-request result=0x00000000'])
            self.assertEqual(result['loader_trace']['events']['gpu-memory']['count'], 2)
            self.assertEqual(result['loader_trace']['events']['gpu-memory']['latest'][-1], sample.decode())
            self.assertEqual(result['loader_trace']['events']['residency']['count'], 2)
            self.assertEqual(result['loader_trace']['events']['residency']['latest'][-1], residency.decode())
            self.assertEqual((output / 'loader-trace.txt').read_bytes(), traced.replace(b'\r\n', b'\n'))
            self.assertEqual(json.loads((output / 'observation.json').read_text()), result)
            self.assertNotIn('private', json.dumps(result))
        self.assertEqual(fixture.reads, [(diagnostics.LOCAL, diagnostics.PROBE_REPORT, diagnostics.REPORT_LIMIT + 1),
                                         (*LIVE_TRACE, diagnostics.LIVE_LOADER_LIMIT + 1),
                                         (diagnostics.LOCAL, diagnostics.PROBE_REPORT, diagnostics.REPORT_LIMIT + 1)])

    def test_live_loader_inspection_rejects_stale_or_ambiguous_staging_directories(self):
        launch = EPOCH_MS + 1
        stale = [stage(LIVE_STAGE, launch - 1),
                 stage('SteamWin32Trial (39)', launch + diagnostics.TRIAL_CREATION_WINDOW_MS + 1)]
        ambiguous = [stage(LIVE_STAGE, launch), stage('SteamWin32Trial (39)', launch + 2)]
        for items, count in ((stale, 0), (ambiguous, 2)):
            fixture = Fixture([{diagnostics.PROBE_REPORT: probe(launch, extra=VERIFIED_STAGE)}], stages=[items])
            with self.assertRaisesRegex(ValueError, f'Found {count}'):
                fixture.inspect_loader(options(run_id=launch))
            self.assertTrue(all(name == diagnostics.PROBE_REPORT for _, name, _ in fixture.reads))

    def test_loader_inspection_reads_the_associated_exit_report_after_cleanup(self):
        launch = EPOCH_MS + 1
        exit_file = f'steam-win32-shadow-{APP_ID}-exit-2274.txt'
        exit_marker = f'steam_shadow_exit_report={exit_file}\r\n'
        fault = 'fault access-violation module=Game.exe rva=0x000AB123 read near-null'
        fixture = Fixture([{
            diagnostics.PROBE_REPORT: probe(launch, extra=VERIFIED_STAGE + exit_marker),
            exit_file: (f'steam_shadow_child_status=exited\r\nsteam_shadow_child_exit_u32=4294930433\r\n'
                        f'steam_shadow_loader={fault}\r\nsteam_shadow_loader={fault}\r\n'
                        'steam_shadow_loader=load C:\\Users\\private\\other.dll\r\n'
                        'steam_shadow_loader_trace=collected\r\n').encode(),
        }])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'loader'
            result = fixture.inspect_loader(options(run_id=launch, output=output))
            self.assertEqual(result['process_exit'], '0xFFFF7001')
            self.assertEqual(result['loader_trace']['source'], 'exit-report')
            self.assertEqual(result['loader_trace']['records'], 2)
            self.assertEqual((output / 'loader-trace.txt').read_text(), (fault + '\n') * 2)
        self.assertEqual([name for _, name, _ in fixture.reads],
                         [diagnostics.PROBE_REPORT, exit_file, diagnostics.PROBE_REPORT])

    def test_loader_inspection_rejects_exit_report_that_changes_during_capture(self):
        launch = EPOCH_MS + 1
        exit_file = f'steam-win32-shadow-{APP_ID}-exit-2274.txt'
        exit_marker = f'steam_shadow_exit_report={exit_file}\r\n'

        class ExitReportChanges(Fixture):
            def read(self, portal, app, folder, name, limit):
                data = super().read(portal, app, folder, name, limit)
                if name == exit_file:
                    self.snapshots[0][diagnostics.PROBE_REPORT] = probe(launch, extra=VERIFIED_STAGE +
                                                                      exit_marker.replace('2274', '2275'))
                return data

        fixture = ExitReportChanges([{
            diagnostics.PROBE_REPORT: probe(launch, extra=VERIFIED_STAGE + exit_marker),
            exit_file: b'steam_shadow_child_status=exited\r\nsteam_shadow_loader_trace=no-output\r\n',
        }])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'loader'
            with self.assertRaisesRegex(ValueError, 'changed during capture'):
                fixture.inspect_loader(options(run_id=launch, output=output))
            self.assertFalse(output.exists())

    def test_loader_inspection_requires_a_terminal_exit_trace_and_matching_hosted_run(self):
        launch = EPOCH_MS + 1
        exit_file = f'steam-win32-shadow-{APP_ID}-exit-2274.txt'
        pointer = VERIFIED_STAGE + f'steam_shadow_exit_report={exit_file}\r\n'
        for extra, expected in ((pointer, 'still pending'),
                                (pointer + 'steam_launch_sdl_run=2275\r\n', 'does not match the hosted launch')):
            fixture = Fixture([{
                diagnostics.PROBE_REPORT: probe(launch, extra=extra),
                exit_file: (b'steam_shadow_child_status=exited\r\n'
                            b'steam_shadow_loader=asset a-complete-record\r\n'),
            }])
            with self.assertRaisesRegex(ValueError, expected):
                fixture.inspect_loader(options(run_id=launch))

    def test_loader_inspection_rejects_exit_fallback_when_a_matching_stage_appears(self):
        launch = EPOCH_MS + 1
        exit_file = f'steam-win32-shadow-{APP_ID}-exit-2274.txt'

        class StageAppears(Fixture):
            def read(self, portal, app, folder, name, limit):
                data = super().read(portal, app, folder, name, limit)
                if name == exit_file:
                    self.stages[0] = [stage(LIVE_STAGE, launch)]
                return data

        fixture = StageAppears([{
            diagnostics.PROBE_REPORT: probe(launch, extra=VERIFIED_STAGE +
                                            f'steam_shadow_exit_report={exit_file}\r\n'),
            exit_file: b'steam_shadow_child_status=exited\r\nsteam_shadow_loader_trace=no-output\r\n',
        }], stages=[[]])
        with self.assertRaisesRegex(ValueError, 'staging directory changed'):
            fixture.inspect_loader(options(run_id=launch))

    def test_live_loader_reports_pipeline_request_ordinals_commit_and_failures(self):
        summary, _ = diagnostics.live_loader_snapshot(
            b'asset graphics-pso-before bytes=0x0000000000001000 flags=0x00000080 available-commit-kib=0x00000100\n'
            b'asset graphics-pso-before bytes=0x0000000000001000 flags=0x00000040 available-commit-kib=0x00000080\n'
            b'asset compute-pso-before bytes=0x0000000000000020 flags=0x00000002 available-commit-kib=0x00000080\n'
            b'asset graphics-pso-after bytes=0x0000000000001000 flags=0x8007000E available-commit-kib=0x00000040\n'
            b'asset graphics-pso-after bytes=0x0000000000001000 flags=0x00000000 available-commit-kib=0x00000060\n'
            b'asset compute-pso-after bytes=0x0000000000000020 flags=0x00000000 available-commit-kib=0x00000070\n'
            b'asset live-pipeline-graphics bytes=0x0000000000000090 flags=0x00001392 available-commit-kib=0x00000077\n'
            b'asset live-pipeline-graphics bytes=0x0000000000000099 flags=0x00000000 available-commit-kib=0x00000081\n')
        self.assertEqual(summary['pipelines'], {
            'graphics': {'requests_at_least': 128, 'latest_sampled_commit_kib': 96,
                         'latest_failure_hresult': '0x8007000E',
                         'latest_counter_sample': {'requests': 153, 'compiler_active': False,
                                                   'available_commit_kib': 129}},
            'compute': {'requests_at_least': 2, 'latest_sampled_commit_kib': 112},
        })

    def test_live_loader_inspection_requires_the_selected_run_and_a_verified_stage(self):
        launch = EPOCH_MS + 1
        for report in (probe(launch, APP_ID + 1, extra=VERIFIED_STAGE), probe(launch + 1, extra=VERIFIED_STAGE),
                       probe(launch)):
            fixture = Fixture([{diagnostics.PROBE_REPORT: report}], stages=[[stage(LIVE_STAGE, launch)]])
            with self.assertRaisesRegex(ValueError, 'does not (?:match|report)'):
                fixture.inspect_loader(options(run_id=launch))
            self.assertEqual(len(fixture.reads), 1)

    def test_live_loader_inspection_discards_data_when_the_report_or_stage_changes(self):
        launch = EPOCH_MS + 1

        class CaptureChanges(Fixture):
            def read(self, portal, app, folder, name, limit):
                data = super().read(portal, app, folder, name, limit)
                if (folder, name) == LIVE_TRACE:
                    self.pause(1)
                return data

        original_report = probe(launch, extra=VERIFIED_STAGE)
        original_stage = [stage(LIVE_STAGE, launch)]
        for report_after, stage_after, message in (
            (probe(launch, run=EPOCH_MS + 2, extra=VERIFIED_STAGE), original_stage, 'launch changed'),
            (original_report, [stage(LIVE_STAGE, launch + 1)], 'staging directory changed'),
            (original_report, original_stage + [stage('SteamWin32Trial (39)', launch)], 'staging directory changed'),
        ):
            fixture = CaptureChanges([
                {diagnostics.PROBE_REPORT: original_report, LIVE_TRACE: b'load example.dll ok\n'},
                {diagnostics.PROBE_REPORT: report_after},
            ], stages=[original_stage, stage_after])
            with tempfile.TemporaryDirectory() as directory:
                output = Path(directory) / 'loader'
                with self.assertRaisesRegex(ValueError, message):
                    fixture.inspect_loader(options(run_id=launch, output=output))
                self.assertFalse(output.exists())

    def test_live_loader_inspection_caps_the_read_and_skips_an_incomplete_final_record(self):
        first = b'asset shell-request-enter\n'
        raw = first + b' ' * (diagnostics.LIVE_LOADER_LIMIT - len(first)) + b'\nasset shell-request-exit\n'
        summary, records = diagnostics.live_loader_snapshot(raw)
        self.assertTrue(summary['truncated'])
        self.assertEqual(summary['bytes_read'], diagnostics.LIVE_LOADER_LIMIT)
        self.assertEqual(summary['events']['shell-request']['count'], 1)
        self.assertEqual(records, ['asset shell-request-enter'])

    def test_export_game_inputs_publishes_only_after_hash_and_manifest_checks(self):
        manifest = (b'"AppState" { "appid" "42" "buildid" "123" "StateFlags" "4" '
                    b""" "installdir" "Example's Game" "InstalledDepots" { "12" { "buildid" "456" } } }""")
        payload = b'The user-owned fixture payload' * 2048
        requests = []

        class Portal:
            def __init__(self, file, final_manifest=manifest):
                self.file, self.final_manifest = file, final_manifest

            def request(self, method, path, **kwargs):
                self_query = parse_qs(urlsplit(path).query)
                requests.append((method, self_query))
                if self_query['filename'] == ['game.exe']:
                    assert 'receive' in kwargs
                    return 200, kwargs['receive'](io.BytesIO(self.file))
                assert self_query['filename'] == ['appmanifest_42.acf']
                return 200, self.final_manifest

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            profile = root / 'source.json'
            profile.write_text(json.dumps({'123': [{'path': 'x64/game.exe', 'size': len(payload),
                                                    'sha256': hashlib.sha256(payload).hexdigest()}]}))
            output = root / 'good'
            inputs = (APP, APP_ID, 'DevelopmentFiles', cli.DEVELOPER_STEAMAPPS_PATH, manifest, profile)
            with redirect_stdout(io.StringIO()):
                cli.export_game_inputs(Portal(payload), *inputs, output)
            self.assertEqual((output / 'x64/game.exe').read_bytes(), payload)
            self.assertEqual(requests[0][1]['path'], [cli.DEVELOPER_STEAMAPPS_PATH + r"\common\Example's Game\x64"])
            self.assertTrue(all(method == 'GET' for method, _ in requests))
            for bad_portal, message in (
                (Portal(payload[:-1]), 'Incomplete Xbox file'),
                (Portal(b'X' + payload[1:]), 'fingerprint mismatch'),
                (Portal(payload + b'x'), 'fingerprint mismatch'),
                (Portal(payload, manifest.replace(b'"123"', b'"124"')), 'installation changed'),
            ):
                bad = root / 'bad'
                with self.assertRaisesRegex(ValueError, message):
                    cli.export_game_inputs(bad_portal, *inputs, bad)
                self.assertFalse(bad.exists())

    def test_game_input_fingerprint_is_read_only_and_bound_to_the_installed_build(self):
        manifest = b'"AppState" { "appid" "42" "buildid" "123" "StateFlags" "4" "installdir" "Fixture" }'
        payload = b'installed SDK fixture' * 60000
        requests = []

        class Portal:
            def __init__(self, final_manifest=manifest):
                self.final_manifest = final_manifest

            def request(self, method, path, **kwargs):
                query = parse_qs(urlsplit(path).query)
                requests.append((method, query))
                if query['filename'] == ['steam_api64.dll']:
                    return 200, kwargs['receive'](io.BytesIO(payload))
                assert query['filename'] == ['appmanifest_42.acf']
                return 200, self.final_manifest

        relative = 'bin/x64/steam_api64.dll'
        inputs = (APP, APP_ID, 'DevelopmentFiles', cli.DEVELOPER_STEAMAPPS_PATH, manifest)
        actual = cli.fingerprint_game_input(Portal(), *inputs, '123', relative)
        self.assertEqual(actual, {'123': [
            {'path': relative, 'size': len(payload), 'sha256': hashlib.sha256(payload).hexdigest()}]})
        self.assertEqual(requests[0][1]['path'], [cli.DEVELOPER_STEAMAPPS_PATH + r'\common\Fixture\bin\x64'])
        self.assertEqual([method for method, _ in requests], ['GET', 'GET'])
        requests.clear()
        with self.assertRaisesRegex(ValueError, 'complete installation of build 124'):
            cli.fingerprint_game_input(Portal(), *inputs, '124', relative)
        with self.assertRaisesRegex(ValueError, 'game-relative'):
            cli.fingerprint_game_input(Portal(), *inputs, '123', '../steam_api64.dll')
        self.assertEqual(requests, [])
        with self.assertRaisesRegex(ValueError, 'installation changed'):
            cli.fingerprint_game_input(Portal(manifest.replace(b'"123"', b'"124"')), *inputs, '123', relative)

    def test_standard_cli_reuses_pinned_setup_and_get_only_requests(self):
        launch = EPOCH_MS + 1
        fingerprint = '1' * 64
        requests = []

        class Portal:
            def __init__(self, url, pin):
                self.authorization = None
                self.pinned = pin
                self.test_url = url

            def request(self, method=None, path=None, **kwargs):
                requests.append(method)
                if method is None:
                    assert self.authorization is None
                    assert self.test_url == 'https://xbox.invalid'
                    return self.pinned
                assert method == 'GET'
                assert self.authorization is not None
                if path.endswith('/packages'):
                    return 200, json.dumps({'InstalledPackages': [APP]}).encode()
                query = parse_qs(urlsplit(path).query)
                assert query['packagefullname'] == [APP['PackageFullName']]
                if path.startswith('/api/filesystem/apps/files?'):
                    assert query['path'] == [diagnostics.TEMP]
                    return 200, json.dumps({'Items': [stage(LIVE_STAGE, launch + 1)]}).encode()
                name = query['filename'][0]
                if name == 'loader-trace.txt':
                    assert query['path'] == [LIVE_TRACE[0]]
                    assert kwargs['read_limit'] == diagnostics.LIVE_LOADER_LIMIT + 1
                    return 200, b'asset boot-wait-single enter\r\n'
                assert query['path'] == [diagnostics.LOCAL]
                if name == diagnostics.PROBE_REPORT:
                    return 200, probe(launch, extra=RENDER_FIELDS + VERIFIED_STAGE)
                if name == MAILBOX:
                    ranges = {
                        'bytes=0-35': struct.pack('<9I', 0x53444C31, 2, 99, 0, 0, 2, 2, 1, 0),
                        'bytes=8294456-8294495': struct.pack('<II6iII', 4, 0x10001, 1, -2, 3, -4, -32768, 32767, 2, 1),
                        'bytes=8294496-8294507': struct.pack('<3I', 6, 7, 5),
                        'bytes=20-23': struct.pack('<I', 2),
                        'bytes=8294456-8294459': struct.pack('<I', 4),
                    }
                    requested = kwargs['headers']['Range']
                    raw = ranges[requested]
                    header = 'bytes ' + requested.removeprefix('bytes=') + '/8303680'
                    response = SimpleNamespace(getheader=lambda key, default: header, read=lambda limit: raw[:limit])
                    return 206, kwargs['receive'](response)
                if name == MAILBOX + '.gpu':
                    assert kwargs['read_limit'] == diagnostics.GPU_MAILBOX_SIZE + 1
                    return 200, gpu_mailbox()
                if name in ('sdl-startup-2274.bmp', 'sdl-startup-2274-late.bmp'):
                    assert kwargs['read_limit'] == diagnostics.BMP_LIMIT + 1
                    return 200, bmp()
                return 200, b''

        command = ['xbox_deploy.py', 'observe', '--version', '1.2.3.4', '--app-id', str(APP_ID),
                   '--run-id', str(launch), '--frame-seconds', '0']
        settings = dict(XBOX_PORTAL_URL='https://xbox.invalid', XBOX_PORTAL_USERNAME='test_user',
                        XBOX_PORTAL_PASSWORD='test_secret', XBOX_PORTAL_CERT_SHA256=fingerprint)
        output, errors = io.StringIO(), io.StringIO()
        with (patch.object(cli, 'DevicePortal', Portal),
              patch.object(cli, 'load_settings', return_value=settings),
              patch('sys.argv', command), redirect_stdout(output), redirect_stderr(errors)):
            cli.main()
        self.assertEqual(json.loads(output.getvalue())['outcome'], 'frame-observed')
        self.assertEqual(errors.getvalue().strip(), 'attaching-to-launch')
        self.assertEqual(requests[0], None)
        self.assertTrue(all(method == 'GET' for method in requests[1:]))
        self.assertNotIn('test_secret', output.getvalue() + errors.getvalue())

        requests.clear()
        output, errors = io.StringIO(), io.StringIO()
        command = ['xbox_deploy.py', 'inspect-input', '--version', '1.2.3.4', '--app-id', str(APP_ID),
                   '--run-id', str(launch), '--keyboard']
        with (patch.object(cli, 'DevicePortal', Portal),
              patch.object(cli, 'load_settings', return_value=settings),
              patch('sys.argv', command), redirect_stdout(output), redirect_stderr(errors)):
            cli.main()
        result = json.loads(output.getvalue())
        self.assertEqual(requests, [None] + ['GET'] * 8)
        self.assertEqual(result['activity']['gamepad'], 'insufficient-samples')
        self.assertEqual(result['samples'][0]['gamepad'], {
            'state': 'unacknowledged', 'serial': 4, 'ack': 2, 'connected': True,
            'buttons': '0x00010001', 'axes': [1, -2, 3, -4, -32768, 32767],
        })
        self.assertEqual(result['samples'][0]['pointer']['state'], 'acknowledged')
        self.assertTrue(result['samples'][0]['keyboard_ready'])
        self.assertEqual(result['samples'][0]['keyboard_queue'], {'read': 6, 'write': 7, 'reset': 5})
        self.assertNotIn('test_secret', output.getvalue() + errors.getvalue())

        requests.clear()
        output, errors = io.StringIO(), io.StringIO()
        command = ['xbox_deploy.py', 'inspect-loader', '--version', '1.2.3.4', '--app-id', str(APP_ID),
                   '--run-id', str(launch)]
        with (patch.object(cli, 'DevicePortal', Portal),
              patch.object(cli, 'load_settings', return_value=settings),
              patch('sys.argv', command), redirect_stdout(output), redirect_stderr(errors)):
            cli.main()
        self.assertEqual(requests, [None, 'GET', 'GET', 'GET', 'GET', 'GET', 'GET'])
        self.assertEqual(json.loads(output.getvalue())['loader_trace']['events']['boot-wait']['count'], 1)
        self.assertNotIn('test_secret', output.getvalue() + errors.getvalue())
        requests.clear()
        output, errors = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'render'
            command = ['xbox_deploy.py', 'inspect-render', '--version', '1.2.3.4', '--app-id', str(APP_ID),
                       '--run-id', str(launch), '--output', str(destination)]
            with (patch.object(cli, 'DevicePortal', Portal),
                  patch.object(cli, 'load_settings', return_value=settings),
                  patch('sys.argv', command), redirect_stdout(output), redirect_stderr(errors)):
                cli.main()
            result = json.loads(output.getvalue())
            self.assertEqual(result['gpu_mailbox']['state'], 'published')
            self.assertEqual(result['gpu_mailbox']['producer_sequence'], 25)
            self.assertEqual((destination / 'bootstrap-late.bmp').read_bytes(), bmp())
            self.assertEqual((destination / 'bootstrap.bmp').read_bytes(), bmp())
            self.assertEqual(json.loads((destination / 'observation.json').read_text()), result)
        self.assertEqual(requests[0], None)
        self.assertTrue(all(method == 'GET' for method in requests[1:]))
        self.assertNotIn('test_secret', output.getvalue() + errors.getvalue())

    def test_host_input_sampling_distinguishes_activity_pending_ack_and_menu(self):
        launch = EPOCH_MS + 1

        class Portal:
            now = 0
            bad_range = False
            wrong_offset = False
            changes_launch = False
            rumble = None

            def pause(self, seconds):
                self.now += seconds

            def request(self, method, path, **kwargs):
                assert method == 'GET'
                query = parse_qs(urlsplit(path).query)
                assert query['packagefullname'] == [APP['PackageFullName']]
                name = query['filename'][0]
                if name == diagnostics.PROBE_REPORT:
                    run = launch + 1 if self.changes_launch and self.now else launch
                    return 200, probe(run, extra=RENDER_FIELDS)
                if name == 'fhd-panel-input.txt':
                    markers = (b'menu_chord=ignored reason=unpaired\r\nmenu_chord=held source=keys\r\n'
                               b'menu_request=ready\r\npanel_window_focus=taken from=other\r\n'
                               b'panel_focus=restored\r\npanel_input=resumed\r\npanel_window_focus=retaken from=none\r\n'
                               b'panel_window_focus=declined from=none\r\n'
                               b'panel_keys=after-show\r\nmenu_request=rea') if self.now else b''
                    return 200, b'panel_input=ready\r\naccount_token=do-not-save\r\n' + markers
                if name == 'fhd-panel-stats.txt':
                    hidden = 5 if self.now else 3
                    return 200, (f'panel_hidden={hidden}\r\npanel_hidden_shell=2\r\npanel_hidden_panel=0\r\n'
                                 f'panel_hidden_window={hidden - 2}\r\npanel_uncovered={hidden + 1}\r\n'
                                 'panel_reordered=0\r\npanel_repeat_presents=7\r\n'
                                 f'panel_presented={600 if self.now else 510}\r\nsecret=do-not-save\r\n').encode()
                if name == MAILBOX + '.rumble':
                    assert kwargs['read_limit'] == 25
                    if self.rumble is None:
                        raise cli.PortalError(404, 'Sidecar does not exist.')
                    return 200, self.rumble
                assert name == MAILBOX
                step = round(self.now * 2)
                serial, ack, confirmed = ((2, 2, 2), (4, 2, 4), (6, 6, 6), (8, 6, 9))[step]
                data = {
                    'bytes=0-35': struct.pack('<9I', 0x53444C31, 0, 0, 0, 0, 0, 0, 0, 0),
                    'bytes=8294456-8294495': struct.pack('<II6iII', serial, 0x10000, 0, 0, 0, 0, -32768, -32768, ack, 1),
                    'bytes=20-23': bytes(4),
                    'bytes=8294456-8294459': struct.pack('<I', confirmed),
                }[kwargs['headers']['Range']]
                offset = kwargs['headers']['Range'].removeprefix('bytes=')
                header = ('bytes 2-37/' if self.wrong_offset else f'bytes {offset}/') + '8303680'

                def read(limit):
                    assert limit == len(data) + 1
                    return data

                response = SimpleNamespace(getheader=lambda key, default: header, read=read)
                return (200 if self.bad_range else 206), kwargs['receive'](response)

        args = options(run_id=launch, seconds=1.5, panel_menu=True, rumble=True)
        fake = Portal()
        fake.rumble = struct.pack('<4IQ', 0x53445231, 9, 9, 0x5F, 9 << 32)
        result = cli.inspect_host_input(args, fake, APP, clock=lambda: fake.now, pause=fake.pause)
        self.assertEqual(result['activity'], {'gamepad': 'host-activity', 'pointer': 'host-idle'})
        self.assertEqual([sample['gamepad']['state'] for sample in result['samples']],
                         ['acknowledged', 'unacknowledged', 'acknowledged', 'updating'])
        self.assertNotIn('buttons', result['samples'][-1]['gamepad'])
        recovered = {'input_resumed': 1, 'focus_restored': 1, 'focus_declined': 0, 'keys_after_show': 1,
                     'window_focus_taken': 1, 'window_focus_retaken': 1, 'window_focus_declined': 1}
        self.assertEqual(result['panel_menu']['counts'], {'panel_ready': 1, 'chord_held': 1, 'chord_from_keys': 1,
                                                          'chord_ignored': 1, 'chord_expired': 0, 'menu_request': 1,
                                                          **recovered})
        self.assertEqual(result['panel_menu']['added'], {'panel_ready': 0, 'chord_held': 1, 'chord_from_keys': 1,
                                                         'chord_ignored': 1, 'chord_expired': 0, 'menu_request': 1,
                                                         **recovered})
        # Two hides while the view was inactive, two shows and 90 presents during the sample.
        self.assertEqual(result['panel_menu']['composition'], {
            'state': 'observed',
            'totals': {'panel_hidden': 5, 'panel_hidden_shell': 2, 'panel_hidden_panel': 0, 'panel_hidden_window': 3,
                       'panel_uncovered': 6, 'panel_reordered': 0, 'panel_repeat_presents': 7,
                       'panel_presented': 600},
            'added': {'panel_hidden': 2, 'panel_hidden_shell': 0, 'panel_hidden_panel': 0, 'panel_hidden_window': 2,
                      'panel_uncovered': 2, 'panel_reordered': 0, 'panel_repeat_presents': 0, 'panel_presented': 90}})
        self.assertEqual(result['rumble'], {'state': 'armed', 'presenter_attached': True, 'bridge_attached': True,
                                           'nonzero_requested': True, 'nonzero_published': True,
                                           'nonzero_applied': True, 'stop_applied': True, 'device_error': False})
        self.assertNotIn('do-not-save', json.dumps(result))
        self.assertNotIn(MAILBOX, json.dumps(result))
        fake = Portal()
        result = cli.inspect_host_input(args, fake, APP, clock=lambda: fake.now, pause=fake.pause)
        self.assertEqual(result['rumble'], {'state': 'unavailable'})
        fake = Portal()
        fake.bad_range = True
        with self.assertRaisesRegex(ValueError, 'exact requested SDL mailbox range'):
            cli.inspect_host_input(args, fake, APP, clock=lambda: fake.now, pause=fake.pause)
        fake = Portal()
        fake.wrong_offset = True
        with self.assertRaisesRegex(ValueError, 'exact requested SDL mailbox range'):
            cli.inspect_host_input(args, fake, APP, clock=lambda: fake.now, pause=fake.pause)
        fake = Portal()
        fake.changes_launch = True
        with tempfile.TemporaryDirectory() as directory:
            args.output = Path(directory) / 'input'
            with self.assertRaisesRegex(ValueError, 'changed during input sampling'):
                cli.inspect_host_input(args, fake, APP, clock=lambda: fake.now, pause=fake.pause)
            self.assertFalse(args.output.exists())

    def test_host_rumble_snapshot_keeps_old_sidecars_readable_and_flags_transitions(self):
        magic = 0x53445231
        self.assertEqual(cli.host_rumble_snapshot(None), {'state': 'unavailable'})
        self.assertEqual(cli.host_rumble_snapshot(bytes(24)), {'state': 'invalid'})
        self.assertEqual(cli.host_rumble_snapshot(bytes(25)), {'state': 'invalid'})
        old = cli.host_rumble_snapshot(struct.pack('<4IQ', magic, 0, 8, 0, 0))
        self.assertEqual(old.pop('state'), 'disarmed')
        self.assertFalse(any(old.values()))
        changing = cli.host_rumble_snapshot(struct.pack('<4IQ', magic, 0, 8, 0x2F, 8 << 32))
        self.assertEqual(changing['state'], 'updating')
        self.assertTrue(changing['nonzero_applied'])
        self.assertTrue(changing['device_error'])
        self.assertFalse(changing['stop_applied'])


MEASURED = (b'audio meter=ready\r\n'
            b'audio window=1 peak-milli=29 audible=15/100\r\n'
            b'pso timing result=0x00000000\r\n'
            b'pso kind=G utc=19:14:13.851 us=48210 result=0x00000000\r\n'
            b'audio window=2 peak-milli=0 audible=0/100\r\n'
            b'pso kind=C utc=19:14:13.910 us=2210 result=0x80070057\r\n'
            b'dxgi dred-query result=0x00000000\r\n'
            b'dxgi dred-node queue=Mesa list=Frame completed=0x0003/0x0008 ops=01 02 03 [04] 05 \r\n'
            b'dxgi dred-fault va=0x0000000012340000 existing=Texture:0x0D freed=-:0x0C\r\n'
            b'audio window=3 peak-milli=36 audible=100/100\r\n')


class ObserveArgumentTests(unittest.TestCase):
    def test_observe_accepts_an_hour_long_session(self):
        class Reached(Exception):
            pass

        base = ['xbox_deploy.py', 'observe', '--version', '1.2.3.4', '--app-id', str(APP_ID)]
        # Validation passes and the command goes on to read the portal settings.
        with (patch.object(cli, 'load_settings', side_effect=Reached),
              patch('sys.argv', base + ['--timeout', '3600', '--frame-seconds', '3600']), self.assertRaises(Reached)):
            cli.main()
        for extra in (['--timeout', '3601'], ['--frame-seconds', '3601'], ['--timeout', '0']):
            with (self.subTest(extra=extra), patch('sys.argv', base + extra), redirect_stderr(io.StringIO()) as errors,
                  self.assertRaises(SystemExit)):
                cli.main()
            self.assertIn('1–3600 second timeout', errors.getvalue())


class LoaderDiagnosticTests(unittest.TestCase):
    def test_measurement_records_are_kept_in_order_and_summarized(self):
        lines = diagnostics.complete_loader_lines(b'load game.dll ok source=package\r\n' + MEASURED
                                                  + b'audio window=4 peak-milli=1 audible=1/100 C:\\private\r\n'
                                                  + b'pso kind=X utc=19:14:13.851 us=1 result=0x00000000\r\n'
                                                  + b'dxgi dred-fault va=0x0000000012340000 existing=C:\\private:0x0D\r\n')
        self.assertEqual(len(lines), 11)
        measured = diagnostics.diagnostic_lines(lines)
        self.assertEqual(measured, MEASURED.decode().splitlines())
        self.assertEqual(diagnostics.unique_loader_lines(lines),
                         ['load game.dll ok source=package', 'dxgi dred-query result=0x00000000'])
        summary = diagnostics.diagnostic_summary(measured)
        windows = ['audio window=1 peak-milli=29 audible=15/100', 'audio window=2 peak-milli=0 audible=0/100',
                   'audio window=3 peak-milli=36 audible=100/100']
        self.assertEqual(summary['audio'], {
            'meter': 'ready', 'windows': 3, 'window_seconds': 10, 'first_window': 1, 'last_window': 3,
            'audible_windows': 1, 'silent_windows': 1, 'unread_windows': 0, 'peak_milli_max': 36,
            'first': windows, 'latest': windows,
        })
        self.assertEqual(summary['pipelines']['timing'], 'ready')
        self.assertEqual(summary['pipelines']['kinds'], {'graphics': 1, 'compute': 1})
        self.assertEqual(summary['pipelines']['total_ms'], 50.42)
        self.assertEqual(summary['pipelines']['max_ms'], 48.21)
        self.assertEqual(summary['pipelines']['failures'], 1)
        self.assertEqual(summary['device_removed']['incomplete_command_lists'], 1)
        self.assertTrue(summary['device_removed']['page_fault'])
        self.assertEqual(len(summary['device_removed']['records']), 3)
        unavailable = diagnostics.diagnostic_summary(['audio meter=unavailable stage=endpoint result=0x80070490'])
        self.assertEqual(unavailable['audio']['meter'], 'unavailable: stage=endpoint result=0x80070490')
        self.assertEqual(unavailable['audio']['windows'], 0)

    def test_steam_relay_worker_and_status_records_are_listed_and_summarized(self):
        general = ['asset steam-relay-override=InitRelayNetworkAccess mode=worker-status',
                   'asset steam-relay=worker call=1 utc=20261126T015010.112Z',
                   'asset steam-relay=worker-done call=1 us=830 utc=20261126T015010.113Z',
                   'asset steam-relay-status=polling interval_ms=250 slow_us=2000',
                   'asset steam-relay=shutdown wait_us=12']
        status = ['asset steam-relay-status avail=3 config=3 relay=1 ping=0 init_ms=1 utc=20261126T015010.114Z '
                  'msg=Fetching_network_config',
                  'asset steam-relay-status avail=3 config=100 relay=3 ping=1 init_ms=1840 utc=20261126T015011.953Z msg=',
                  'asset steam-relay-status avail=100 config=100 relay=100 ping=0 init_ms=4102 '
                  'utc=20261126T015014.215Z msg=OK',
                  'asset steam-relay-status avail=-10 config=100 relay=-101 ping=0 init_ms=101550 '
                  'utc=20261126T015151.663Z msg=Retrying']
        slow = ['asset steam-relay-status-slow us=2400 utc=20261126T015011.000Z',
                'asset steam-relay-status-slow us=120500 utc=20261126T015151.600Z']
        lines = general + status + slow
        self.assertTrue(all(diagnostics.LOADER_TRACE.fullmatch(line) for line in lines))
        self.assertFalse(any(diagnostics.diagnostic_record(line) for line in general))
        self.assertTrue(all(diagnostics.diagnostic_record(line) for line in status + slow))
        self.assertFalse(diagnostics.diagnostic_record('asset steam-relay-status avail=100 config=100 relay=100 ping=0 '
                                                       'init_ms=1 utc=20261126T015014.215Z msg=a b'))
        summary = diagnostics.loader_summary(lines, 1024)
        self.assertEqual(summary['events']['steam']['count'], len(lines))
        self.assertEqual(summary['recent'], general)
        self.assertEqual(summary['diagnostics']['steam_relay'], {
            'changes': 4, 'reached_current': True, 'current_init_ms': 4102, 'current_utc': '20261126T015014.215Z',
            'latest_avail': -10, 'records': status, 'slow_polls': 2, 'slow_max_ms': 120.5,
            'slowest': [slow[1], slow[0]], 'event_limit_reached': False})
        never = diagnostics.diagnostic_summary(status[:2])['steam_relay']
        self.assertFalse(never['reached_current'])
        self.assertIsNone(never['current_init_ms'])
        self.assertEqual(never['slow_polls'], 0)

    def test_steam_delay_shift_tests_are_listed_and_summarized(self):
        lines = ['asset steam-relay-override=InitRelayNetworkAccess mode=worker',
                 'asset steam-init-override=SteamInternal_SteamAPI_Init delay_ms=10000',
                 'asset steam-init=delayed export=SteamInternal_SteamAPI_Init call=1 delay_ms=10000 '
                 'utc=20261126T015000.100Z',
                 'asset steam-init=called export=SteamInternal_SteamAPI_Init call=1 slept_ms=10002 us=41800 result=0 '
                 'utc=20261126T015010.144Z',
                 'asset steam-relay=worker call=1 utc=20261126T015010.200Z',
                 'asset steam-relay=worker-delay call=1 delay_ms=30000 utc=20261126T015010.200Z',
                 'asset steam-relay=worker-start call=1 waited_ms=30008 utc=20261126T015040.208Z',
                 'asset steam-relay=worker-done call=1 us=830 utc=20261126T015040.209Z']
        self.assertTrue(all(diagnostics.LOADER_TRACE.fullmatch(line) for line in lines))
        self.assertFalse(any(diagnostics.diagnostic_record(line) for line in lines))
        summary = diagnostics.loader_summary(lines, 1024)
        self.assertEqual(summary['events']['steam']['count'], len(lines))
        self.assertEqual(summary['steam_shift'], {
            'relay': {'delay_ms': 30000, 'scheduled_utc': '20261126T015010.200Z', 'waited_ms': 30008,
                      'started_utc': '20261126T015040.208Z', 'outcome': 'worker-done', 'call_us': 830},
            'init': {'export': 'SteamInternal_SteamAPI_Init', 'delay_ms': 10000,
                     'delayed_utc': '20261126T015000.100Z', 'slept_ms': 10002, 'call_us': 41800, 'result': 0,
                     'called_utc': '20261126T015010.144Z'}})
        # Shutdown during the delay: the worker skips the real call.
        skipped = diagnostics.loader_summary(lines[4:7] + ['asset steam-relay=worker-skipped call=1 '
                                                           'utc=20261126T015012.000Z'], 512)['steam_shift']
        self.assertEqual(skipped['relay']['outcome'], 'worker-skipped')
        self.assertIsNone(skipped['relay']['call_us'])
        self.assertNotIn('init', skipped)
        self.assertNotIn('steam_shift', diagnostics.loader_summary(lines[:1], 64))

    def test_fence_wait_trace_is_listed_and_summarized(self):
        # The lines runtime/win32/d3d12-fence-trace.c writes (formats in tests/steam-d3d12-fence-trace.test.cpp).
        lines = ['asset d3d12-fence mode=trace source=package-file hooks=pending',
                 'asset d3d12-fence install result=0x00000000 tables=3 mode=trace utc=20261126T133820.004Z',
                 'asset d3d12-fence selftest result=0x00000000 wait_us=211 utc=20261126T133820.005Z',
                 'asset d3d12-fence null_waits=470 early=0 max_wait_us=9100 exec=478 utc=20261126T133858.000Z',
                 'asset d3d12-fence first-early mode=trace value=91234 completed=91233 wait_us=12 '
                 'utc=20261126T133859.960Z',
                 'asset d3d12-fence null_waits=476 early=3 max_wait_us=16210 exec=480 event_waits=2 '
                 'utc=20261126T133900.000Z',
                 'asset d3d12-fence-total mode=trace t_s=60 null_waits=946 early=3 max_wait_us=16210 exec=958 '
                 'event_waits=2 settled=0 timeouts=0 failed=0 utc=20261126T133920.000Z']
        self.assertTrue(all(diagnostics.LOADER_TRACE.fullmatch(line) for line in lines))
        self.assertFalse(any(diagnostics.diagnostic_record(line) for line in lines))
        summary = diagnostics.loader_summary(lines, 2048)
        self.assertEqual(summary['events']['d3d12-fence']['count'], len(lines))
        self.assertEqual(summary['events']['d3d12-fence']['latest'][-1], lines[-1])
        self.assertEqual(summary['d3d12_fence'], {
            'mode': 'trace', 'source': 'package-file', 'hooks': 'pending', 'install_result': '0x00000000',
            'tables': 3, 'selftest_result': '0x00000000', 'selftest_wait_us': 211, 'seconds': 2,
            'null_waits': 946, 'early': 3, 'exec': 958, 'event_waits': 2, 'settled': 0, 'timeouts': 0, 'failed': 0,
            'max_wait_us': 16210, 'max_settle_us': 0, 'max_exec_per_second': 480, 'verdict': 'early-returns',
            'first_early': lines[4], 'early_seconds': ['20261126T133900.000Z'], 'timeouts_logged': []})

        # Wait mode: early returns that then settle, and one that timed out after 2 s.
        waited = ['asset d3d12-fence mode=wait source=package-file override=invalid hooks=pending',
                  'asset d3d12-fence null_waits=10 early=2 max_wait_us=40 exec=12 settled=1 max_settle_us=820 '
                  'timeouts=1 utc=20261126T133900.000Z',
                  'asset d3d12-fence timeout mode=wait value=7 completed=6 wait_us=3 settle_us=2000104 '
                  'settle_completed=6 utc=20261126T133900.500Z']
        fence = diagnostics.loader_summary(waited, 512)['d3d12_fence']
        self.assertEqual((fence['mode'], fence['source'], fence['settled'], fence['timeouts']),
                         ('wait', 'package-file override=invalid', 1, 1))
        self.assertEqual(fence['max_settle_us'], 820)
        self.assertEqual(fence['timeouts_logged'], [waited[2]])
        self.assertIsNone(fence['install_result'])

        # No early return in the waits the hooks saw refutes the hypothesis for them; batches without any
        # NULL-event wait mean the hooks did not reach the fence Mesa waits on.
        quiet = diagnostics.loader_summary(lines[:4], 512)['d3d12_fence']
        self.assertEqual((quiet['verdict'], quiet['early'], quiet['first_early']), ('no-early-returns', 0, None))
        unreached = diagnostics.loader_summary(
            ['asset d3d12-fence null_waits=0 early=0 max_wait_us=0 exec=480 utc=20261126T133858.000Z'], 128)
        self.assertEqual(unreached['d3d12_fence']['verdict'], 'no-null-waits')
        self.assertNotIn('d3d12_fence', diagnostics.loader_summary(['asset residency mode=native source=default '
                                                                     'hooks=none'], 64))

    def test_pipeline_events_from_a_replay_mode_are_summarized_by_outcome(self):
        lines = ['pso timing result=0x00000000',
                 'pso kind=S utc=10:00:00.000 us=5800000 result=0x00000000 cache=miss',
                 'pso kind=S utc=10:00:30.000 us=2100 result=0x00000000 cache=wait-hit',
                 'pso kind=S utc=10:01:00.000 us=105000 result=0x00000000 cache=early',
                 'pso kind=G utc=10:01:01.000 us=38000 result=0x00000000 cache=root-mismatch',
                 'pso kind=G utc=10:01:02.000 us=3000 result=0x00000000']
        self.assertTrue(all(diagnostics.diagnostic_record(line) for line in lines))
        pipelines = diagnostics.diagnostic_summary(lines)['pipelines']
        self.assertEqual(pipelines['events_over_2ms'], 5)
        self.assertEqual(pipelines['kinds'], {'stream': 3, 'graphics': 2})
        self.assertEqual(pipelines['outcomes'], {'miss': 1, 'wait-hit': 1, 'early': 1, 'root-mismatch': 1})
        self.assertEqual(pipelines['max_ms'], 5800.0)
        # Passthrough events carry no outcome, and the summary keeps its shape.
        self.assertNotIn('outcomes', diagnostics.diagnostic_summary(lines[-1:])['pipelines'])
        self.assertFalse(diagnostics.diagnostic_record('pso kind=G utc=10:01:02.000 us=3000 result=0x00000000 cache=C:\\x'))

    def test_loader_inspection_keeps_measurement_lines_and_summarizes_them(self):
        launch = EPOCH_MS + 1
        fixture = Fixture([{
            diagnostics.PROBE_REPORT: probe(launch, extra=VERIFIED_STAGE),
            LIVE_TRACE: b'asset shell-request result=0x00000000\r\n' + MEASURED,
        }], stages=[[stage(LIVE_STAGE, launch + 5)]])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'loader'
            result = fixture.inspect_loader(options(run_id=launch, output=output))
            trace = result['loader_trace']
            self.assertEqual(trace['records'], 11)
            self.assertEqual(trace['recent'], ['asset shell-request result=0x00000000',
                                               'dxgi dred-query result=0x00000000'])
            self.assertEqual(trace['diagnostics']['audio']['windows'], 3)
            self.assertEqual(trace['diagnostics']['pipelines']['events_over_2ms'], 2)
            saved = (output / 'loader-trace.txt').read_bytes()
            self.assertEqual(saved, (b'asset shell-request result=0x00000000\r\n' + MEASURED).replace(b'\r\n', b'\n'))


class ResilientObserverTests(unittest.TestCase):
    launch = EPOCH_MS + 1

    def outage(self, start, end, error):
        class Flaky(Fixture):
            def read(self, portal, app, folder, name, limit):
                if start <= self.now < end:
                    raise error
                return super().read(portal, app, folder, name, limit)

            def request(self, method, path, **kwargs):
                if start <= self.now < end:
                    raise error
                if path == '/api/resourcemanager/processes':
                    return 200, json.dumps({'Processes': [{'ImageName': 'Game.exe'}]}).encode()
                return super().request(method, path, **kwargs)

        running = {diagnostics.PROBE_REPORT: probe(self.launch, extra=VERIFIED_STAGE + RENDER_FIELDS),
                   LIVE_TRACE: MEASURED}
        return Flaky([{diagnostics.PROBE_REPORT: probe()}, running], stages=[[], [stage(LIVE_STAGE, self.launch)]])

    def test_short_timeouts_are_retried_with_backoff_and_recorded_as_a_gap(self):
        fixture = self.outage(3, 6, TimeoutError(errno.ETIMEDOUT, 'Operation timed out'))
        progress = []
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'observation'
            result = diagnostics.observe(options(output=output, image_name='game.exe', frame_seconds=8, timeout=40),
                                         fixture, APP, fixture.read, lambda raw: raw.decode(), PortalError,
                                         clock=lambda: fixture.now, wall_clock=lambda: EPOCH_MS / 1000 + fixture.now,
                                         pause=fixture.pause, progress=progress.append)
            self.assertEqual(result['outcome'], 'frame-observed')
            self.assertEqual(result['portal']['retries'], 3)
            self.assertEqual(result['portal']['skipped_reads'], 0)
            gap, = result['portal']['gaps']
            self.assertEqual(gap['error'], f'TimeoutError errno={errno.ETIMEDOUT}')
            self.assertEqual((gap['failed_attempts'], gap['seconds'], gap['skipped_reads']), (3, 3.5, 0))
            self.assertIn(f'portal-unreachable TimeoutError errno={errno.ETIMEDOUT}; retrying', progress)
            self.assertIn('portal-recovered after 3.5s', progress)
            self.assertEqual(json.loads((output / 'observation.json').read_text())['portal'], result['portal'])

    def test_long_outage_skips_reads_keeps_polling_and_does_not_report_the_game_gone(self):
        fixture = self.outage(3, 15, ConnectionResetError(errno.ECONNRESET, 'Connection reset by peer'))
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'observation'
            result = fixture.observe(options(output=output, image_name='game.exe', frame_seconds=20, timeout=40))
            self.assertEqual(result['outcome'], 'frame-observed')
            self.assertTrue(result['game_process_listed'])
            gap, = result['portal']['gaps']
            self.assertEqual(gap['error'], f'ConnectionResetError errno={errno.ECONNRESET}')
            self.assertGreater(gap['skipped_reads'], 1)
            self.assertEqual(result['portal']['skipped_reads'], gap['skipped_reads'])
            # The live loader copy taken before the outage survives it.
            self.assertEqual((output / 'loader-diagnostics.txt').read_bytes(), MEASURED.replace(b'\r\n', b'\n'))

    def test_certificate_change_is_fatal_but_saves_what_was_already_copied(self):
        fixture = self.outage(3, 99, CertificateChanged('a' * 64, 'b' * 64))
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'observation'
            with self.assertRaises(CertificateChanged) as raised:
                fixture.observe(options(output=output, frame_seconds=20, timeout=40))
            self.assertIn('a' * 64, str(raised.exception))
            self.assertIn('Nothing was trusted automatically', str(raised.exception))
            self.assertEqual(fixture.now, 3)
            saved = json.loads((output / 'observation.json').read_text())
            self.assertEqual(saved['outcome'], 'portal-certificate-changed')
            self.assertNotIn('portal', saved)
            self.assertEqual(saved['loader_diagnostics']['audio']['windows'], 3)
            self.assertEqual((output / 'loader-diagnostics.txt').read_bytes(), MEASURED.replace(b'\r\n', b'\n'))
            self.assertFalse((output / 'fhd-present-times.bin').exists())

    def test_measurement_lines_survive_cleanup_of_the_staging_folder_at_exit(self):
        exit_file = f'steam-win32-shadow-{APP_ID}-exit-2274.txt'
        running = probe(self.launch, extra=VERIFIED_STAGE + f'steam_shadow_exit_report={exit_file}\r\n')
        exited = (b'steam_shadow_child_status=exited\r\nsteam_shadow_child_exit_u32=0\r\n'
                  b'steam_shadow_loader=load game.dll ok source=package\r\nsteam_shadow_loader_trace=collected\r\n')
        old = stage('SteamWin32Trial (37)', 1)
        live = stage(LIVE_STAGE, self.launch)
        fixture = Fixture([
            {diagnostics.PROBE_REPORT: probe()},
            {diagnostics.PROBE_REPORT: running, LIVE_TRACE: b'load game.dll ok source=package\r\n' + MEASURED[:60]},
            {diagnostics.PROBE_REPORT: running, LIVE_TRACE: b'load game.dll ok source=package\r\n' + MEASURED},
            {diagnostics.PROBE_REPORT: running, exit_file: exited},
        ], stages=[[old], [old, live], [old, live], [old]])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'observation'
            result = fixture.observe(options(output=output, timeout=20))
            self.assertEqual(result['outcome'], 'game-exited')
            self.assertEqual(result['live_loader']['stage'], LIVE_STAGE)
            self.assertEqual(result['live_loader']['reads'], 2)
            self.assertEqual(result['loader_diagnostics']['audio']['windows'], 3)
            self.assertEqual((output / 'loader-diagnostics.txt').read_bytes(), MEASURED.replace(b'\r\n', b'\n'))
            # The ordinary trace keeps its merged form; the exit report repeats the load record last.
            self.assertEqual((output / 'loader-trace.txt').read_text(),
                             'dxgi dred-query result=0x00000000\nload game.dll ok source=package\n')

    def test_attached_observer_copies_the_live_trace_from_the_launch_staging_folder(self):
        fixture = Fixture([{diagnostics.PROBE_REPORT: probe(self.launch, extra=VERIFIED_STAGE + RENDER_FIELDS),
                            LIVE_TRACE: MEASURED}],
                          stages=[[stage('SteamWin32Trial (37)', self.launch - 60_000), stage(LIVE_STAGE, self.launch + 900)]])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'observation'
            result = fixture.observe(options(run_id=self.launch, output=output))
            self.assertEqual(result['outcome'], 'frame-observed')
            self.assertEqual(result['live_loader']['stage'], LIVE_STAGE)
            self.assertTrue((output / 'loader-diagnostics.txt').exists())
            self.assertNotIn(diagnostics.TEMP + '\\SteamWin32Trial (37)', [folder for folder, _, _ in fixture.reads])
