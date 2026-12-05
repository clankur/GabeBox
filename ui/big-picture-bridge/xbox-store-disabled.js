// GabeBox plays the games an account already owns. Purchases happen in Steam on
// another device, and new purchases reach this library through Steam itself.
const xboxStoreNoticeTitle = 'Buy games on Steam';
const xboxStoreNotice = 'GabeBox plays the Steam games you already own. To buy a game, use the Steam app ' +
    'on your phone, Steam on a PC, or store.steampowered.com. Your purchase appears in this library once ' +
    'Steam finishes it.';

// Steam UI 1794536281 asks its parental manager (module 54069, export jR) whether
// each Store entry point is blocked: Home store content, search suggestions,
// store notifications, wallet and Settings links, and the Store start page.
// Report EParentalFeature Store (1) as blocked there and leave every other
// feature, app and route to Valve's own logic. No Family View lock is set, so
// Valve installs no navigation blocker. The setup block reason (5) opens no
// unlock dialog. The gamepad main menu (module 80096) lists Store without a
// feature check, so its Store row opens the notice instead of the Store.
function installXboxStoreDisabled(runtime) {
    const parentalModule = 54069, menuModule = 80096, listModule = 93750;
    const storeFeature = 1, setupBlockReason = 5;
    const parental = runtime.m?.[parentalModule], menu = runtime.m?.[menuModule];
    if (typeof parental !== 'function' || typeof menu !== 'function' ||
        runtime.c?.[parentalModule] || runtime.c?.[menuModule]) return;

    runtime.m[parentalModule] = function (module, exports, require) {
        const result = parental.call(this, module, exports, require);
        const manager = exports.jR;
        const featureReason = manager?.GetFeatureBlockReason, urlBlocked = manager?.BIsURLBlocked;
        if (typeof featureReason !== 'function' || typeof urlBlocked !== 'function' ||
            typeof manager.GetURLFeature !== 'function') return result;
        manager.GetFeatureBlockReason = function (feature, ...rest) {
            return feature === storeFeature ? setupBlockReason : featureReason.call(this, feature, ...rest);
        };
        // Valve checks links only while a lock is active. Store links stay closed.
        manager.BIsURLBlocked = function (url, ...rest) {
            return this.GetURLFeature(url) === storeFeature || urlBlocked.call(this, url, ...rest);
        };
        return result;
    };

    function showNotice() {
        const {jsx} = runtime(62540);
        const {o0: Dialog} = runtime(64243);
        const owner = runtime(5757).oy.ActiveWindowInstance?.BrowserWindow ?? window;
        runtime(12302).pg(jsx(Dialog, {strTitle: xboxStoreNoticeTitle, strDescription: xboxStoreNotice,
            bAlertDialog: true, onOK() {}, onCancel() {}}), owner);
    }
    function withoutStore(items) {
        return items.map(item => {
            if (item?.key !== 'store' || !item.route) return item;
            const {route, routeState, ...rest} = item;
            return {...rest, action: showNotice, active: false};
        });
    }
    runtime.m[menuModule] = function (module, exports, require) {
        let list;
        const scopedRequire = new Proxy(require, {apply(target, self, args) {
            const value = Reflect.apply(target, self, args);
            if (args[0] !== listModule || typeof value?.Le !== 'function') return value;
            return list ??= {...value, Le: items => withoutStore(value.Le(items))};
        }});
        return menu.call(this, module, exports, scopedRequire);
    };
}
