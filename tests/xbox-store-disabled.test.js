const test = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {runInNewContext} = require('node:vm');
const source = readFileSync(require.resolve('../ui/big-picture-bridge/xbox-store-disabled.js'), 'utf8');

// A webpack-shaped runtime with the three Valve modules the adapter touches.
function environment({executed = []} = {}) {
    const shown = [];
    const storeUrl = 'https://store.steampowered.com/app/620/';
    class Parental {
        get hasAnyLocks() { return false; }
        GetFeatureBlockReason(feature = 0) { return feature === 15 ? 2 : 0; }
        GetURLFeature(url) { return url?.startsWith('https://store.steampowered.com/') ? 1 : 2; }
        BIsURLBlocked(url) { return this.hasAnyLocks && this.GetFeatureBlockReason(this.GetURLFeature(url)) !== 0; }
        BIsFeatureBlocked(feature) { return this.GetFeatureBlockReason(feature) !== 0; }
    }
    const modules = {
        54069(module, exports) { exports.jR = new Parental(); },
        93750(module, exports) { exports.Le = items => (items ?? []).filter(Boolean); exports.other = 'kept'; },
        80096(module, exports, require) {
            const list = require(93750);
            exports.items = () => list.Le([
                {key: 'home', route: '/library/home', label: 'Home'},
                false,
                {key: 'store', route: '/steamweb', routeState: {url: storeUrl}, label: 'Store', icon: 'store-icon'},
                {key: 'chat', action: 'open-chat', active: false, label: 'Chat'}
            ]);
            exports.other = list.other;
        },
        62540(module, exports) { exports.jsx = (type, props) => ({type, props}); },
        64243(module, exports) { exports.o0 = 'ConfirmDialog'; },
        5757(module, exports) { exports.oy = {ActiveWindowInstance: {BrowserWindow: 'gamepad-window'}}; },
        12302(module, exports) { exports.pg = (element, owner) => shown.push({element, owner}); }
    };
    const cache = Object.fromEntries(executed.map(id => [id, {}]));
    function require(id) {
        if (!cache[id]) {
            const module = {exports: {}};
            cache[id] = module;
            require.m[id].call(module.exports, module, module.exports, require);
        }
        return cache[id].exports;
    }
    require.m = modules;
    require.c = cache;
    const originals = {...modules};
    runInNewContext(source + '\ninstallXboxStoreDisabled', {window: 'host-window'})(require);
    return {require, shown, originals, storeUrl};
}

test('only the Store feature is blocked, with no Family View lock', () => {
    const {require, storeUrl} = environment();
    const parental = require(54069).jR;
    assert.equal(parental.GetFeatureBlockReason(1), 5);
    assert.equal(parental.BIsFeatureBlocked(1), true);
    assert.equal(parental.BIsFeatureBlocked(2), false);
    assert.equal(parental.BIsFeatureBlocked(11), false);
    assert.equal(parental.GetFeatureBlockReason(15), 2, 'other features keep Valve reasons');
    assert.equal(parental.GetFeatureBlockReason(), 0, 'the default feature still uses Valve logic');
    assert.equal(parental.BIsURLBlocked(storeUrl), true);
    assert.equal(parental.BIsURLBlocked('https://steamcommunity.com/'), false);
    assert.equal(parental.hasAnyLocks, false);
});

test('the main-menu Store row opens the buy-on-Steam notice instead of the Store route', () => {
    const {require, shown} = environment();
    const menu = require(80096);
    const items = menu.items();
    assert.deepEqual(items.map(item => item.key), ['home', 'store', 'chat']);
    const store = items[1];
    assert.equal(store.route, undefined);
    assert.equal(store.routeState, undefined);
    assert.equal(store.active, false);
    assert.equal(store.label, 'Store');
    assert.equal(store.icon, 'store-icon');
    assert.equal(items[0].route, '/library/home');
    assert.equal(items[2].action, 'open-chat');
    assert.equal(menu.other, 'kept', 'the rest of the list module is unchanged');
    store.action();
    assert.equal(shown.length, 1);
    assert.equal(shown[0].owner, 'gamepad-window');
    assert.equal(shown[0].element.type, 'ConfirmDialog');
    assert.equal(shown[0].element.props.strTitle, 'Buy games on Steam');
    assert.match(shown[0].element.props.strDescription, /already own/);
    assert.match(shown[0].element.props.strDescription, /store\.steampowered\.com/);
    assert.equal(shown[0].element.props.bAlertDialog, true);
    assert.equal(require(93750).Le([{key: 'store', route: '/steamweb'}])[0].route, '/steamweb',
        'other callers of the shared list helper keep the original Store item');
});

test('modules that already ran are left alone', () => {
    const {require, originals} = environment({executed: [54069]});
    assert.equal(require.m[54069], originals[54069]);
    assert.equal(require.m[80096], originals[80096]);
});
