function installXboxStartupMovieProbe(host, missingOverride) {
    if (!missingOverride || typeof xboxNativeWindow === 'undefined' ||
        xboxNativeWindow.deviceFamily !== 'Windows.Xbox') return;
    const fetch = window.fetch;
    let reported = false;
    window.fetch = function (input, options) {
        // Match the pinned owner's exact override probe. The package was checked
        // for this optional file before signing, and the shipped movie stays local.
        if (input !== '/uioverrides/movies/bigpicture_startup.webm' ||
            options?.method !== 'HEAD' || Object.keys(options).length !== 1)
            return Reflect.apply(fetch, this, arguments);
        if (!reported) {
            reported = true;
            try { host.postMessage({method: 'startup-movie-override-js', state: 'absent-404'}); } catch (_) {}
        }
        return Promise.resolve(new Response(null, {status: 404, statusText: 'Not Found'}));
    };
}

// Steam UI 1794536281. The account page plays Valve's boot movie, with its sound,
// while this renderer starts out of sight. When the page reports that it played,
// the stock movie hook (module 5326, export j) reports no movie, so Valve's copy is
// not played a second time behind the page. The first call decides for every later
// call: Valve keeps the result of its first render in component state. The stock
// hook still runs on every call, which keeps React's hook order unchanged.
function installXboxStartupMovieChoice(runtime, pagePlayed) {
    const movieModule = 5326;
    const factory = runtime.m?.[movieModule];
    if (typeof factory !== 'function' || typeof runtime.d !== 'function' || runtime.c?.[movieModule]) return;
    let skip;
    function choose(hook) {
        return function () {
            const result = Reflect.apply(hook, this, arguments);
            skip ??= pagePlayed() === true;
            return skip ? {bIsLoadingMovie: false, bIsExpectedToLoad: false} : result;
        };
    }
    runtime.m[movieModule] = function (module, exports, require) {
        const scopedRequire = new Proxy(require, {get(target, property, receiver) {
            if (property !== 'd') return Reflect.get(target, property, receiver);
            return (destination, definitions) => {
                if (destination !== exports || typeof definitions.j !== 'function') return require.d(destination, definitions);
                const getOriginal = definitions.j;
                let wrapped;
                return require.d(destination, {...definitions, j: () => wrapped ??= choose(getOriginal())});
            };
        }});
        return factory.call(this, module, exports, scopedRequire);
    };
}
