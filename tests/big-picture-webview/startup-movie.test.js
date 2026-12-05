const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(require.resolve('../../ui/big-picture-bridge/xbox-startup-movie.js'), 'utf8');
const override = '/uioverrides/movies/bigpicture_startup.webm';

function fixture(missingOverride, deviceFamily = 'Windows.Xbox') {
    const calls = [], receipts = [];
    const window = {fetch(...args) {
        calls.push({owner: this, args});
        return Promise.resolve(new Response(null, {status: 200}));
    }};
    const host = {postMessage(message) { receipts.push(message); }};
    vm.runInNewContext(source + '\ninstallXboxStartupMovieProbe(host, missingOverride);',
        {window, host, missingOverride, xboxNativeWindow: {deviceFamily}, Response});
    return {window, calls, receipts};
}

test('an absent packaged override completes only the pinned Xbox HEAD probe', async () => {
    const {window, calls, receipts} = fixture(true);
    assert.equal((await window.fetch(override, {method: 'HEAD'})).status, 404);
    assert.equal((await window.fetch(override, {method: 'HEAD'})).status, 404);
    assert.deepEqual(calls, []);
    assert.equal(receipts.length, 1);
    assert.equal(receipts[0].method, 'startup-movie-override-js');
    assert.equal(receipts[0].state, 'absent-404');

    const other = {method: 'HEAD', cache: 'reload'};
    assert.equal((await window.fetch(override, other)).status, 200);
    assert.equal((await window.fetch(override)).status, 200);
    const stock = '/movies/bigpicture_startup.webm';
    assert.equal((await window.fetch(stock, {method: 'HEAD'})).status, 200);
    assert.equal(calls[0].owner, window);
    assert.deepEqual(calls.map(call => call.args), [[override, other], [override], [stock, {method: 'HEAD'}]]);
});

test('the existing override and other platform keep normal resource handling', async () => {
    for (const app of [fixture(false), fixture(true, 'Windows.Desktop')]) {
        assert.equal((await app.window.fetch(override, {method: 'HEAD'})).status, 200);
        assert.equal(app.calls.length, 1);
        assert.deepEqual(app.receipts, []);
    }
});

function movieRuntime() {
    const calls = [];
    const stock = {strMovieUrl: '/movies/bigpicture_startup.webm', bIsLoadingMovie: false, bIsExpectedToLoad: true};
    const runtime = id => { throw new Error('unexpected module ' + id); };
    runtime.d = (exports, definition) => {
        for (const key in definition) {
            if (!Object.hasOwn(exports, key)) Object.defineProperty(exports, key, {enumerable: true, get: definition[key]});
        }
    };
    runtime.c = {};
    runtime.m = {5326(module, exports, require) {
        require.d(exports, {j: () => function () { calls.push('j'); return stock; }, K: () => () => 'preview'});
    }};
    function load() {
        const module = {exports: {}};
        runtime.m[5326](module, module.exports, runtime);
        return module.exports;
    }
    return {runtime, calls, stock, load};
}

function installChoice(runtime, played) {
    vm.runInNewContext(source + '\ninstallXboxStartupMovieChoice(runtime, played);', {runtime, played, Reflect, Proxy});
}

test('a movie the account page played is not played again by Valve', () => {
    const {runtime, calls, load} = movieRuntime();
    let state;
    installChoice(runtime, () => state === 'played');
    const exports = load();
    state = 'played';
    assert.deepEqual({...exports.j()}, {bIsLoadingMovie: false, bIsExpectedToLoad: false});
    // The decision holds even if the answer changes, and the stock hook still runs each time.
    state = 'none';
    assert.deepEqual({...exports.j()}, {bIsLoadingMovie: false, bIsExpectedToLoad: false});
    assert.deepEqual(calls, ['j', 'j']);
    assert.equal(exports.K(), 'preview');
});

test('Valve keeps its own movie when the page did not play it or had not answered yet', () => {
    for (const first of [undefined, 'none']) {
        const {runtime, stock, load} = movieRuntime();
        let state = first;
        installChoice(runtime, () => state === 'played');
        const exports = load();
        assert.equal(exports.j(), stock);
        state = 'played';
        assert.equal(exports.j(), stock);
    }
});

test('an already loaded or missing movie module is left alone', () => {
    const loaded = movieRuntime();
    loaded.runtime.c[5326] = {};
    const factory = loaded.runtime.m[5326];
    installChoice(loaded.runtime, () => true);
    assert.equal(loaded.runtime.m[5326], factory);
    const missing = movieRuntime();
    delete missing.runtime.m[5326];
    installChoice(missing.runtime, () => true);
    assert.equal(missing.runtime.m[5326], undefined);
});
