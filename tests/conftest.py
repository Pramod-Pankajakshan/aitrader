"""
conftest.py — pytest path fix for SimpleBot test suite.

Core problems:
  A. Stale tokens_config picked up from the wrong directory.
  B. test_v4915.py mutates the REAL tokens_config module object in place
     (tc.TOKEN_REGISTRY = {XRP, UNI, SOL only}).  Any module that imported
     tokens_config BEFORE test_v4915.py (e.g. test_token_refactor.py → `tc`)
     still holds a reference to the SAME object, so its TOKEN_REGISTRY is now
     wrong at test-execution time even though its collection-time import was fine.
     Fix: restore the module's attributes IN PLACE using importlib.util.
  C. test_manual_override.py installs a 9-pair fake exchange (has .init).
     It must survive for that module's own items but be purged at file boundaries.
  D. Raw stubs (no __file__, no .init) from test_v499/test_v4916/test_v4918
     must not bleed into unrelated files.

Strategy:
  _fix_path_and_purge_stubs(at_module_boundary)
  ├── Fix sys.path
  ├── tokens_config:
  │     • Pure stub (no __file__): delete from sys.modules
  │     • Real file, mutated (TOKEN_REGISTRY < _MIN_REAL_TOKENS):
  │         RESTORE IN PLACE via importlib.util (so existing references see the fix)
  │         then set _tc_was_mutated = True
  ├── If _tc_was_mutated: also patch simplebot & exchange_binance IN PLACE
  ├── exchange_binance stubs:
  │     • at_module_boundary=True  → purge ALL non-BOT_ROOT stubs (incl. .init fakes)
  │     • at_module_boundary=False → purge only stubs WITHOUT .init
  └── stub-only modules: purge if no __file__

  pytest_collectstart → dispatch with at_module_boundary = isinstance(collector, Module)
  pytest_runtest_setup → restore test_manual_override's fake exchange if gone
"""
import sys
import os

BOT_ROOT   = os.path.dirname(os.path.abspath(__file__))
PARENT_DIR = os.path.dirname(BOT_ROOT)

_MIN_REAL_TOKENS = 10   # real tokens_config has 27; stubs/mutations have 3
_MIN_REAL_PAIRS  = 5    # real exchange_binance has 27; contaminated has 3

_STUB_ONLY = frozenset({
    'ml_data', 'capital_manager', 'bootstrap_model', 'signal_engine',
    # numpy/pandas stubs injected by test_v4915.py cause RecursionError on macOS
    # when test_rally_detector.py later tries to import the real packages.
    # Purge them at every module boundary so real numpy/pandas always load fresh.
    'numpy', 'pandas',
    # requests stub from test_v4915/test_dca_stabilization has no .get attribute;
    # test_train_model mock.patch('requests.get', ...) needs the real module.
    'requests',
})


def _restore_in_place(mod):
    """Reload a module from its own __file__ and restore ALL public attributes."""
    _file = getattr(mod, '__file__', None)
    if not _file:
        return
    if _file.endswith('.pyc'):
        _file = _file[:-1]
    if not os.path.isfile(_file):
        return
    try:
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location('_restore_tmp_', _file)
        _fresh = _ilu.module_from_spec(_spec)
        _spec.loader.exec_module(_fresh)
        for _attr in dir(_fresh):
            if not _attr.startswith('__'):
                try:
                    setattr(mod, _attr, getattr(_fresh, _attr))
                except Exception:
                    pass
    except Exception:
        pass


def _fix_path_and_purge_stubs(at_module_boundary=False):
    """Clean sys.path and fix contaminated/stale module stubs."""

    # ── 1. Fix sys.path ────────────────────────────────────────────────────────
    for _p in (PARENT_DIR, BOT_ROOT):
        while _p in sys.path:
            sys.path.remove(_p)
    sys.path.insert(0, BOT_ROOT)

    # ── 2. tokens_config ───────────────────────────────────────────────────────
    #    Pure stubs: delete.
    #    Mutated real copies: RESTORE IN PLACE (so existing `tc` references
    #    in test_token_refactor.py etc. automatically pick up the restored data).
    _tc_was_mutated = False
    for _key in list(sys.modules.keys()):
        if _key != 'tokens_config' and not _key.endswith('.tokens_config'):
            continue
        _tc   = sys.modules[_key]
        _file = getattr(_tc, '__file__', None)
        _from_bot = bool(_file) and BOT_ROOT in _file

        if not _from_bot:
            # Pure stub (no __file__ or wrong location) — may have already contaminated
            # exchange_binance (e.g. test_v4915 installs stub tokens_config, then simplebot
            # imports exchange_binance from real file but with only 3-token TOKEN_REGISTRY).
            del sys.modules[_key]
            _tc_was_mutated = True   # force step 3 to patch exchange_binance + simplebot
        elif len(getattr(_tc, 'TOKEN_REGISTRY', {})) < _MIN_REAL_TOKENS:
            # Real file, mutated in place by test_v4915.py
            _restore_in_place(_tc)          # update the object test_token_refactor holds
            _tc_was_mutated = True

    # ── 3. If tokens_config was mutated, patch exchange_binance + simplebot ─────
    if _tc_was_mutated:
        try:
            _tc_now = sys.modules.get('tokens_config')
            # If we deleted a pure stub, tokens_config is gone — reimport from BOT_ROOT
            if _tc_now is None:
                import importlib as _il
                try:
                    _tc_now = _il.import_module('tokens_config')
                except Exception:
                    pass
            _reg = getattr(_tc_now, 'TOKEN_REGISTRY', {}) if _tc_now else {}
            if len(_reg) >= _MIN_REAL_TOKENS:
                # Patch exchange_binance PAIRS etc. if contaminated
                _eb = sys.modules.get('exchange_binance')
                if _eb is not None and len(getattr(_eb, 'PAIRS', {})) < _MIN_REAL_PAIRS:
                    _min_ov = getattr(_eb, '_MIN_ORDER_OVERRIDES', {})
                    _eb.PAIRS          = {sym: v[0] for sym, v in _reg.items()}
                    _eb.QTY_DECIMALS   = {v[0]: v[2] for sym, v in _reg.items()}
                    _eb.PRICE_DECIMALS = {v[0]: v[3] for sym, v in _reg.items()}
                    _eb.MIN_ORDER_USD  = {v[0]: _min_ov.get(v[0], 10.0)
                                          for sym, v in _reg.items()}
                # Patch simplebot TOKEN_REGISTRY / TOKENS / APPROVED_TOKENS if contaminated
                _sb = sys.modules.get('simplebot')
                if _sb is not None and len(getattr(_sb, 'TOKEN_REGISTRY', {})) < _MIN_REAL_TOKENS:
                    _ts = getattr(_tc_now, 'TRADEABLE_SYMBOLS', list(_reg.keys()))
                    _sb.TOKEN_REGISTRY    = _reg
                    _sb.TRADEABLE_SYMBOLS = _ts
                    # Rebuild APPROVED_TOKENS and TOKENS (built at import time, now stale)
                    _approved = {"BTC", "ETH"} | set(_ts)
                    _sb.APPROVED_TOKENS = _approved
                    _eb2 = sys.modules.get('exchange_binance')
                    if _eb2 is not None and hasattr(_eb2, 'pair'):
                        _sb.TOKENS = {sym: _eb2.pair(sym) for sym in _approved}
                    elif _eb2 is not None and hasattr(_eb2, 'PAIRS'):
                        _sb.TOKENS = {sym: _eb2.PAIRS.get(sym, f"{sym}USD")
                                      for sym in _approved}
        except Exception:
            pass

    # ── 3b. Restore sb._CM if test_v4915 replaced it with _FakeCM (no _state) ─
    try:
        _sb2 = sys.modules.get('simplebot')
        if _sb2 is not None:
            _cm_obj = getattr(_sb2, '_CM', None)
            if _cm_obj is not None and not hasattr(_cm_obj, '_state'):
                # Purge stub capital_manager so the real one can load
                _cm_mod = sys.modules.get('capital_manager')
                if _cm_mod is not None and getattr(_cm_mod, '__file__', None) is None:
                    del sys.modules['capital_manager']
                import importlib as _il3
                _real_cm_mod = _il3.import_module('capital_manager')
                _real_CM_cls = getattr(_real_cm_mod, 'CapitalManager', None)
                if _real_CM_cls is not None:
                    _sb2._CM = _real_CM_cls(
                        getattr(_sb2, 'TOKEN_REGISTRY', {}),
                        getattr(_sb2, '_RISK_PARAMS', {}),
                    )
    except Exception:
        pass

    # ── 4. exchange_binance stubs ──────────────────────────────────────────────
    _eb = sys.modules.get('exchange_binance')
    if _eb is not None:
        _eb_file  = getattr(_eb, '__file__', None)
        _from_bot = bool(_eb_file) and BOT_ROOT in _eb_file
        _has_init = hasattr(_eb, 'init')

        if not _from_bot:
            if at_module_boundary:
                # Crossing to a new file: purge ALL non-BOT_ROOT stubs
                # (including the .init fake from test_manual_override so it
                # does not bleed into test_token_refactor, test_v451 etc.)
                del sys.modules['exchange_binance']
            elif not _has_init:
                # Same file, raw stub (no .init) — purge
                del sys.modules['exchange_binance']
            # Same file + has .init → KEEP (test_manual_override's fake
            # must survive between its own test items so clear_state() works)

    # ── 5. Stub-only modules ───────────────────────────────────────────────────
    for _key in _STUB_ONLY:
        _mod = sys.modules.get(_key)
        if _mod is not None and getattr(_mod, '__file__', None) is None:
            del sys.modules[_key]


# Run once at startup
_fix_path_and_purge_stubs(at_module_boundary=True)

# Remove stale keystore so simplebot falls through to the input() path
# (which test files patch with fake values). A real keystore in the cloud
# sandbox causes InvalidToken errors because the password is fake.
_ks = os.path.join(BOT_ROOT, "trading.keystore")
if os.path.exists(_ks):
    try:
        os.remove(_ks)
    except Exception:
        pass


def pytest_collectstart(collector):
    """Re-run fix before each collection node; detect module (file) boundaries."""
    try:
        import pytest as _pytest
        _is_module = isinstance(collector, (_pytest.Module, _pytest.Package))
    except Exception:
        _is_module = False
    _fix_path_and_purge_stubs(at_module_boundary=_is_module)


def pytest_runtest_setup(item):
    """Before each test:
    1. Restore test_manual_override's fake exchange if needed.
    2. Restore sb._CM if test_v4915 left it as _FakeCM (no _state attr).
    """
    # ── Ensure sb.usd_bal is non-zero for tests that call trade_size() ─────
    # trade_size() uses CapitalManager.get_trade_size(usd_bal, ...) to compute
    # per-token caps; if usd_bal=0 (module-level default) CM caps everything to $0.
    if 'test_risk_mode' in str(item.fspath):
        try:
            _sb = sys.modules.get('simplebot')
            if _sb is not None and getattr(_sb, 'usd_bal', 0.0) == 0.0:
                _sb.usd_bal = 1000.0
        except Exception:
            pass

    # ── Restore fake exchange for test_manual_override ──────────────────────
    if 'test_manual_override' in str(item.fspath):
        if 'exchange_binance' not in sys.modules:
            for _name in ('test_manual_override', 'tests.test_manual_override'):
                _tmo = sys.modules.get(_name)
                if _tmo and hasattr(_tmo, '_make_fake_exchange'):
                    sys.modules['exchange_binance'] = _tmo._make_fake_exchange()
                    break

    # ── Restore sb._CM if it was replaced with _FakeCM (no _state) ─────────
    try:
        _sb = sys.modules.get('simplebot')
        if _sb is not None:
            _cm = getattr(_sb, '_CM', None)
            if _cm is not None and not hasattr(_cm, '_state'):
                _cm_mod = sys.modules.get('capital_manager')
                if _cm_mod is not None and getattr(_cm_mod, '__file__', None) is None:
                    del sys.modules['capital_manager']
                import importlib as _il4
                _rcm = _il4.import_module('capital_manager')
                _RCM = getattr(_rcm, 'CapitalManager', None)
                if _RCM is not None:
                    _jf  = getattr(_sb, 'JOURNAL_FILE', '/tmp/journal.jsonl')
                    _dsdir = os.path.join(BOT_ROOT, 'datastore')
                    _sf  = os.path.join(_dsdir, 'capital_state.json')
                    _dt  = getattr(_sb, 'DAILY_TARGET', 10.0)
                    _sb._CM = _RCM(
                        journal_file=_jf,
                        state_file=_sf,
                        trade_usd_config=20.0,
                        daily_target=_dt,
                    )
    except Exception:
        pass
