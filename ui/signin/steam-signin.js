(function () {
    "use strict";

    var status = document.getElementById("status");
    var canvas = document.getElementById("code");
    var retry = document.getElementById("retry");
    var cancel = document.getElementById("cancel");
    var rememberRow = document.getElementById("remember-session");
    var remember = document.getElementById("remember");
    var signin = document.getElementById("signin");
    var library = document.getElementById("library");
    var libraryCount = document.getElementById("library-count");
    var list = document.getElementById("library-list");
    var search = document.getElementById("library-search");
    var empty = document.getElementById("library-empty");
    var entryName = document.getElementById("entry-name");
    var signOut = document.getElementById("sign-out");
    var play = document.getElementById("play");
    var download = document.getElementById("download");
    var cloudSaves = document.getElementById("cloud-saves");
    var cloudPanel = document.getElementById("cloud-saves-panel");
    var cloudRestore = document.getElementById("cloud-saves-open");
    var cloudBackup = document.getElementById("cloud-backup");
    var cloudBackupSummary = document.getElementById("cloud-backup-summary");
    var cloudRestoreDescription = document.getElementById("cloud-restore-description");
    var cloudBackupRequest = 0;
    var cloudStatus = document.getElementById("cloud-saves-status");
    var downloadStatus = document.getElementById("download-status");
    var bigPictureMode = document.documentElement.getAttribute("data-steam-big-picture") === "true";
    // Set EdgeHTML's navigation mode before QR or saved-session recovery starts.
    var originalInputMode = navigator.gamepadInputEmulation;
    if (bigPictureMode && originalInputMode !== undefined) navigator.gamepadInputEmulation = "keyboard";
    var bigPictureStatus;
    // Valve's Big Picture opens with a boot movie and sound. The renderer starts out
    // of sight, so once the saved session returns this page plays that movie from the
    // verified Steam client in its place, and holds the last frame until Big Picture
    // is shown. The package carries no Valve files: development packages keep the
    // client in the package, published ones download it to LocalState on first run.
    var valveClientRelease = "1794536281";
    var startupMovie, startupMoviePlayed = false;
    function loadStartupMovie(clientSetup) {
        if (!bigPictureMode || startupMovie) return startupMovie;
        try {
            var layer = document.createElement("div");
            var video = document.createElement("video");
            var movie = {layer: layer, video: video, shown: false};
            layer.id = "big-picture-startup";
            layer.hidden = true;
            layer.setAttribute("aria-hidden", "true");
            video.preload = "auto";
            movie.started = new Promise(function (resolve) { movie.settle = resolve; });
            video.addEventListener("playing", function () {
                if (startupMovie === movie) startupMoviePlayed = true;
                movie.settle(true);
            });
            video.addEventListener("error", function () { movie.settle(false); });
            // Decoding holds a few hundred MB in this process while Big Picture still
            // warms up. Keep the final frame as a picture and let the decoder go.
            video.addEventListener("ended", function () {
                if (startupMovie !== movie) return;
                try {
                    var still = document.createElement("canvas");
                    still.width = video.videoWidth;
                    still.height = video.videoHeight;
                    still.getContext("2d").drawImage(video, 0, 0, still.width, still.height);
                    layer.appendChild(still);
                } catch (_) { /* Without the still frame the layer stays black. */ }
                releaseStartupVideo(movie);
            });
            layer.appendChild(video);
            var downloaded = clientSetup === "ready";
            var folder = downloaded ? Windows.Storage.ApplicationData.current.localFolder :
                Windows.ApplicationModel.Package.current.installedLocation;
            var path = "ValveClient\\" + (downloaded ? valveClientRelease + "\\" : "") +
                "steamui\\movies\\bigpicture_startup.webm";
            document.body.appendChild(layer);
            startupMovie = movie;
        } catch (_) {
            return null; // The movie is presentation only. Startup continues without it.
        }
        Promise.resolve().then(function () { return folder.tryGetItemAsync(path); }).then(function (file) {
            if (startupMovie !== movie) return;
            if (!file || typeof URL === "undefined" || typeof URL.createObjectURL !== "function") return movie.settle(false);
            movie.url = URL.createObjectURL(file);
            video.src = movie.url;
            if (movie.shown) playStartupMovie();
        }).catch(function () { movie.settle(false); });
        return movie;
    }
    function playStartupMovie(clientSetup) {
        var movie = loadStartupMovie(clientSetup);
        if (!movie) return;
        movie.shown = true;
        movie.layer.hidden = false;
        if (!movie.url) return;
        try {
            var playing = movie.video.play();
            if (playing && typeof playing.then === "function") playing.then(null, function () { movie.settle(false); });
        } catch (_) { movie.settle(false); }
    }
    function releaseStartupVideo(movie) {
        try {
            movie.video.pause();
            movie.video.removeAttribute("src");
            movie.video.load();
        } catch (_) { /* The element is removed regardless. */ }
        if (movie.video.parentNode) movie.video.parentNode.removeChild(movie.video);
        if (movie.url) URL.revokeObjectURL(movie.url);
        movie.url = null;
    }
    function stopStartupMovie() {
        var movie = startupMovie;
        if (!movie) return;
        startupMovie = null;
        movie.settle(false);
        releaseStartupVideo(movie);
        if (movie.layer.parentNode) movie.layer.parentNode.removeChild(movie.layer);
    }
    // Asked by Valve's renderer at its start: "played" lets it skip its own copy.
    function startupMovieState() {
        var movie = startupMovie;
        if (startupMoviePlayed || !movie || !movie.shown) return Promise.resolve(startupMoviePlayed ? "played" : "none");
        var timer;
        var limit = new Promise(function (resolve) { timer = setTimeout(function () { resolve(false); }, 3000); });
        return Promise.race([movie.started, limit]).then(function () {
            clearTimeout(timer);
            return startupMoviePlayed ? "played" : "none";
        });
    }
    function showBigPictureStatus(message) {
        // Any status, or its removal once Big Picture is shown, ends the boot movie.
        stopStartupMovie();
        if (!bigPictureStatus) {
            bigPictureStatus = document.createElement("p");
            bigPictureStatus.id = "big-picture-status";
            bigPictureStatus.setAttribute("role", "status");
            document.body.appendChild(bigPictureStatus);
        }
        bigPictureStatus.textContent = message;
        bigPictureStatus.hidden = !message;
    }
    var current;
    var entries = [];
    var selected;
    var transfer;
    var launching = false;
    var signingOut = false;
    var restoring = false;
    var pendingPrerequisitePlay;
    // The XAML entry receives launch arguments before navigating this account page.
    try {
        var activationKey = "steamPrerequisitePlayActivation";
        var activationSettings = Windows.Storage.ApplicationData.current.localSettings.values;
        if (activationSettings.hasKey(activationKey)) {
            var activationArgs = activationSettings.lookup(activationKey);
            activationSettings.remove(activationKey);
            pendingPrerequisitePlay = steamGameLaunch.parsePrerequisiteRestart(activationArgs);
        }
    } catch (_) { /* Continue ordinary Steam startup if activation settings are unavailable. */ }
    // XAML already delivered activation through LocalSettings. StartPage
    // packages receive their own activation event from WebUIApplication.
    if (document.documentElement.getAttribute("data-steam-primary-xaml") !== "true") {
        try {
            var webApplication = Windows.UI && Windows.UI.WebUI && Windows.UI.WebUI.WebUIApplication;
            if (webApplication) webApplication.addEventListener("activated", function (event) {
                if (event.kind === Windows.ApplicationModel.Activation.ActivationKind.launch &&
                        event.previousExecutionState === Windows.ApplicationModel.Activation.ApplicationExecutionState.terminated) {
                    var request = steamGameLaunch.parsePrerequisiteRestart(event.arguments);
                    if (request) pendingPrerequisitePlay = request;
                }
            });
        } catch (_) { /* A host without StartPage activation can still sign in. */ }
    }
    // Only packaged adapters can be selected. Steam library metadata supplies the AppID.
    var hostedGames = window.xcomDosRuntime ? [{
        appId: window.xcomDosRuntime.appId,
        backend: "dosbox",
        phaseField: "steam_dos_phase",
        authorizedLine: "steam_dos_install=verified",
        authorize: function (runner, appId, attempt) {
            return runner.authorizeDosGame(appId, attempt.file, attempt.report);
        },
        start: window.xcomDosRuntime.start
    }] : [];
    if (window.steamSdlRuntimes) hostedGames = hostedGames.concat(window.steamSdlRuntimes);

    function httpClient() {
        var filter = new Windows.Web.Http.Filters.HttpBaseProtocolFilter();
        filter.allowAutoRedirect = false;
        return new Windows.Web.Http.HttpClient(filter);
    }

    function bounded(operation) {
        var timer = setTimeout(function () { operation.cancel(); }, 10000);
        return operation.then(function (value) {
            clearTimeout(timer);
            return value;
        }, function (error) {
            clearTimeout(timer);
            throw error;
        });
    }

    function byteString(tag, value) {
        return String.fromCharCode(tag) + unsignedVarint(String(value.length)) + value;
    }

    function unsignedVarint(decimal) {
        // Use decimal division to preserve Valve's entire uint64 client ID in the Xbox web host.
        if (!/^[0-9]{1,20}$/.test(decimal)) throw new Error("Invalid identifier");
        var output = "";
        do {
            var remainder = 0;
            var quotient = "";
            for (var i = 0; i < decimal.length; i++) {
                var part = remainder * 10 + Number(decimal.charAt(i));
                var digit = Math.floor(part / 128);
                if (quotient || digit) quotient += digit;
                remainder = part % 128;
            }
            output += String.fromCharCode(remainder + (quotient ? 128 : 0));
            decimal = quotient;
        } while (decimal);
        return output;
    }

    function steamRequest(client, method, message) {
        var form = new Windows.Web.Http.HttpStringContent(
            "input_protobuf_encoded=" + encodeURIComponent(btoa(message)),
            Windows.Storage.Streams.UnicodeEncoding.utf8, "application/x-www-form-urlencoded"
        );
        var target = new Windows.Foundation.Uri(
            "https://api.steampowered.com/IAuthenticationService/" + method + "/v1/?format=json"
        );
        return bounded(client.postAsync(target, form)).then(function (response) {
            form.close();
            var code = response.headers.hasKey("X-EResult") ? response.headers.lookup("X-EResult") : "";
            if (!response.isSuccessStatusCode || (code && code !== "1")) {
                response.close();
                throw new Error("Valve rejected the request");
            }
            return bounded(response.content.readAsStringAsync()).then(function (body) {
                response.close();
                return JSON.parse(body).response;
            }, function () {
                response.close();
                throw new Error("Valve response could not be read");
            });
        }, function () {
            form.close();
            throw new Error("Valve is unreachable");
        });
    }

    function showCode(url) {
        if (!/^https:\/\/s\.team\/q\/[a-zA-Z0-9/_-]+$/.test(url)) throw new Error("Invalid Valve code");
        drawCode(canvas, url);
        canvas.hidden = false;
    }

    function drawCode(target, url) {
        var qr = qrcode(0, "M");
        qr.addData(url);
        qr.make();
        var size = qr.getModuleCount();
        var scale = 12;
        target.width = target.height = (size + 8) * scale;
        var context = target.getContext("2d");
        context.fillStyle = "#fff";
        context.fillRect(0, 0, target.width, target.height);
        context.fillStyle = "#000";
        for (var y = 0; y < size; y++) {
            for (var x = 0; x < size; x++) {
                if (qr.isDark(y, x)) context.fillRect((x + 4) * scale, (y + 4) * scale, scale, scale);
            }
        }
    }

    function clearCode() {
        canvas.hidden = true;
        canvas.width = canvas.height = 0;
    }

    function steamTokenClaims(refresh) {
        var part = refresh.split(".")[1];
        if (!part) throw new Error("Valve did not return an account identity");
        part = part.replace(/-/g, "+").replace(/_/g, "/");
        while (part.length % 4) part += "=";
        var claims = JSON.parse(atob(part));
        var id = claims.sub;
        if (typeof id !== "string" || !/^[0-9]{17,20}$/.test(id)) throw new Error("Invalid Valve account identity");
        var expiry = claims.exp;
        if (typeof expiry !== "number" || Math.floor(expiry) !== expiry || expiry <= 0 || expiry > 4294967295) {
            expiry = 0;
        }
        return { id: id, expiry: expiry };
    }

    function finish(attempt, display, marker) {
        if (current !== attempt || attempt.done) return;
        attempt.done = true;
        clearTimeout(attempt.timer);
        attempt.client.close();
        stopStartupMovie();
        clearCode();
        cancel.hidden = true;
        rememberRow.hidden = true;
        retry.hidden = false;
        retry.focus();
        status.textContent = display;
        if (marker && attempt.file) {
            Windows.Storage.FileIO.writeTextAsync(attempt.file, attempt.prefix + marker +
                "\r\nstatus=steam-core-complete\r\n").done(null, function () {});
        }
    }

    function errorCheckpoint(field, error) {
        var code = error && error.number;
        if (typeof code !== "number" || !isFinite(code)) return "";
        return "\r\n" + field + "=0x" + ("00000000" + (code >>> 0).toString(16)).slice(-8);
    }

    function select(button) {
        if (selected) selected.setAttribute("aria-pressed", "false");
        if (selected !== button) closeCloudSaves();
        selected = button;
        if (button) button.setAttribute("aria-pressed", "true");
        entryName.textContent = button ? button.entry.name : "";
        updateActions();
        if (button && button.entry.game) checkLocalInstall(button.entry);
        if (button && canDownloadCloudBackup()) checkCloudTrial(current);
    }

    function canDownloadCloudBackup() {
        return !bigPictureMode && !!cloudBackup && typeof XboxProbe.Native.ProbeRunner.steamCloudSnapshot === "function";
    }

    function checkCloudTrial(attempt, changed) {
        if (!attempt || attempt.cloudTrialChecked) return;
        attempt.cloudTrialChecked = true;
        var packageInfo = Windows.ApplicationModel.Package.current;
        Promise.resolve(packageInfo.installedLocation.tryGetItemAsync("steam-cloud-snapshot-trial.txt")).then(function (marker) {
            return marker ? Windows.Storage.FileIO.readTextAsync(marker) : "";
        }).then(function (text) {
            if (current !== attempt || signingOut || !text) return;
            attempt.cloudTrialApp = steamCloud.trialApp(text, XboxProbe.Native.ProbeRunner.steamSessionSteamId());
            if (changed) changed();
            else updateActions();
        }).catch(function () {});
    }

    function firstCloudAction() {
        return cloudBackup && !cloudBackup.hidden ? cloudBackup : cloudRestore;
    }

    function refreshCloudBackups(entry) {
        if (!entry || !cloudBackup || cloudBackup.hidden) return;
        var request = ++cloudBackupRequest;
        Promise.resolve().then(function () {
            return XboxProbe.Native.ProbeRunner.steamCloudSnapshot(entry.id, false);
        }).catch(function () { return "failed"; }).then(function (status) {
            if (request === cloudBackupRequest && selected && selected.entry === entry && !cloudPanel.hidden) {
                cloudBackupSummary.textContent = steamCloud.backups(status);
            }
        });
    }

    function closeCloudSaves() {
        ++cloudBackupRequest;
        cloudPanel.hidden = true;
        cloudSaves.setAttribute("aria-expanded", "false");
        cloudStatus.textContent = "";
        if (cloudBackupSummary) cloudBackupSummary.textContent = "";
    }

    function updateActions() {
        var focused = document.activeElement;
        var entry = selected && selected.entry;
        play.hidden = !entry || !entry.game || !entry.installed;
        download.hidden = !entry || !entry.game || !!entry.installed;
        var installed = entry && entry.game && entry.installed;
        var canRestore = installed && steamCloud.canRestore(entry.id);
        var canBackUp = installed && canDownloadCloudBackup() && steamCloud.supported(entry.id, current && current.cloudTrialApp);
        cloudSaves.hidden = !canRestore && !canBackUp;
        play.disabled = download.disabled = cloudSaves.disabled = launching || restoring || !!transfer;
        cloudRestore.hidden = !canRestore;
        cloudRestore.disabled = cloudSaves.disabled || cloudRestore.hidden;
        if (cloudRestoreDescription) cloudRestoreDescription.hidden = !canRestore;
        if (cloudBackup) {
            cloudBackup.hidden = !canBackUp;
            cloudBackup.disabled = cloudSaves.disabled || cloudBackup.hidden;
        }
        if (cloudSaves.hidden || launching || transfer) closeCloudSaves();
        if (((focused === play || focused === download || focused === cloudSaves) &&
             (focused.hidden || focused.disabled)) ||
             ((focused === cloudRestore || focused === cloudBackup) && cloudPanel.hidden)) {
            (selected || search).focus();
        }
    }

    function primaryAction() {
        return play.hidden ? download : play;
    }

    function nativeStorage(operation, argument) {
        var native = XboxProbe.Native.ProbeRunner;
        return Promise.resolve().then(function () {
            return native.steamLibraryCommand(operation, typeof argument === "object" ?
                JSON.stringify(argument) : (argument || ""));
        }).then(JSON.parse);
    }

    function mountedInstalls(state) {
        var installed = new Set();
        state.folders.forEach(function (folder) {
            if (folder.mounted) folder.apps.forEach(function (app) { installed.add(app.appId); });
        });
        return installed;
    }

    function getSteamAppsFolder() {
        return Windows.Storage.ApplicationData.current.localFolder
            .tryGetItemAsync("SteamLibrary").then(function (folder) {
                return folder ? folder.tryGetItemAsync("steamapps") : null;
            });
    }

    function readLocalInstall(entry, manifestFolder) {
        if (typeof XboxProbe.Native.ProbeRunner.steamLibraryCommand === "function") {
            return nativeStorage("list").then(function (state) { return mountedInstalls(state).has(entry.id); });
        }
        var storage = Windows.Storage;
        return Promise.resolve(manifestFolder === undefined ? getSteamAppsFolder() : manifestFolder).then(function (folder) {
            return folder ? folder.tryGetItemAsync("appmanifest_" + entry.id + ".acf") : null;
        }).then(function (file) {
            return file ? storage.FileIO.readTextAsync(file) : "";
        }).then(function (text) {
            var match = /^\s*"StateFlags"\s*"([0-9]+)"\s*$/mi.exec(text);
            return !!match && (+match[1] & 0x7000a6) === 4;
        });
    }

    function checkLocalInstall(entry) {
        if (entry.installCheck) return entry.installCheck;
        entry.installCheck = readLocalInstall(entry).then(function (installed) {
            entry.installCheck = null;
            entry.installed = installed;
            if (selected && selected.entry === entry) updateActions();
            return installed;
        }, function () {
            entry.installCheck = null;
            return !!entry.installed;
        });
        return entry.installCheck;
    }

    function renderList() {
        var filter = search.value.trim().toLowerCase();
        var fragment = document.createDocumentFragment();
        entries.forEach(function (entry) {
            if (filter && entry.name.toLowerCase().indexOf(filter) < 0) return;
            var button = document.createElement("button");
            var name = document.createElement("span");
            button.type = "button";
            name.className = "tile-name";
            name.textContent = entry.name;
            button.appendChild(name);
            button.entry = entry;
            libraryArt.decorate(button, entry);
            button.setAttribute("aria-pressed", "false");
            fragment.appendChild(button);
        });
        list.textContent = "";
        list.appendChild(fragment);
        empty.hidden = !!list.firstElementChild;
        empty.textContent = entries.length ? "No matching games." : "No games in this library.";
        select(list.firstElementChild);
        libraryArt.schedule();
    }

    function runGameLaunch(attempt, entry, automaticTrial, onExit) {
        if (transfer || launching || restoring) return;
        var fileIO = Windows.Storage.FileIO;
        var complete = "status=steam-core-complete\r\n";
        var launch = steamGameLaunch.forGame(XboxProbe.Native.ProbeRunner, entry.id, hostedGames);
        var runId = Date.now();
        var recovery = attempt.prerequisitePlay;
        if (recovery && recovery.appId === entry.id) attempt.prerequisitePlay = null;
        else recovery = null;
        var report = attempt.libraryReport + "steam_launch_run_id=" + runId + "\r\n" +
            "steam_launch_app_id=" + entry.id + "\r\nsteam_launch_backend=" + launch.backend + "\r\n";
        if (recovery) report += "steam_launch_prerequisite_previous_run_id=" + recovery.runId + "\r\n";
        launching = true;
        stopStartupMovie();
        signOut.disabled = true;
        updateActions();
        downloadStatus.textContent = "Starting " + entry.name + "…";

        function finish(result) {
            var message = " launch could not be confirmed.";
            if (result.indexOf("steam_launch=window-ready\r\n") >= 0) message = " started.";
            if (result.indexOf("steam_dos=guest-started\r\n") >= 0) message = " started in DOSBox.";
            if (result.indexOf("steam_sdl_host_frame=presented\r\n") >= 0) message = " started.";
            if (result.indexOf("steam_launch=not-installed\r\n") >= 0) {
                message = " is on disk, but Steam could not reopen its install.";
            }
            if (result.indexOf("steam_launch=client-rejected\r\n") >= 0) message = " could not start in Steam.";
            if (result.indexOf("steam_launch=source-check-failed\r\n") >= 0) {
                message = result.indexOf("steam_source_check=build-mismatch\r\n") >= 0 ?
                    " has a Steam build this compatibility profile does not recognize." :
                    " could not pass the compatibility file check.";
            }
            if (result.indexOf("steam_launch=save-recovery-error\r\n") >= 0) message = " needs save recovery before it can start.";
            if (/steam_launch=(?:dependency-install-rejected|dependency-install-incomplete)\r\n/.test(result) ||
                    result.indexOf("steam_launch_client_reason=dependency-not-ready\r\n") >= 0) {
                message = " is waiting for a required Steam component.";
            }
            if (result.indexOf("steam_launch_client_reason=invalid-platform\r\n") >= 0) {
                message = " has a Windows build that Steam refused on this Xbox.";
            }
            var restartRequired = /^steam_launch=prerequisite-restart-required\r?$/m.test(result);
            if (restartRequired) message = " needs GabeBox to reopen before it can play.";
            if (/^steam_launch_prerequisite_restart=required\r?$/m.test(result) && !restartRequired)
                message = " could not finish a shared Steam component. Reopen GabeBox before trying again.";
            downloadStatus.textContent = entry.name + message;
            function release() {
                launching = false;
                signOut.disabled = false;
                updateActions();
                return result;
            }
            var saved = fileIO.writeTextAsync(attempt.file, report + result + complete);
            if (!restartRequired || recovery) return saved.then(release, release);
            var appCore = Windows.ApplicationModel.Core && Windows.ApplicationModel.Core.CoreApplication;
            return saved.then(function () {
                var account = XboxProbe.Native.ProbeRunner.steamSessionSteamId();
                var args = steamGameLaunch.prerequisiteRestartArgs(result, account, entry.id, runId);
                if (!args) return release();
                if (!appCore || typeof appCore.requestRestartAsync !== "function") return restartReturned();
                return Promise.resolve(appCore.requestRestartAsync(args)).then(restartReturned, restartReturned);
            }).then(null, restartReturned);

            function restartReturned() {
                return fileIO.writeTextAsync(attempt.file, report + result +
                    "steam_launch_prerequisite_restart_request=unavailable\r\n" + complete).then(release, release);
            }
        }

        return fileIO.writeTextAsync(attempt.file, report + "status=steam-game-launch-starting\r\n").then(function () {
            return launch.start({
                file: attempt.file,
                report: report,
                gameName: entry.name,
                automaticTrial: automaticTrial === true,
                bigPicture: bigPictureMode,
                onExit: onExit,
                checkpoint: function (detail) {
                    return fileIO.writeTextAsync(attempt.file, report + detail + "status=steam-game-launch-starting\r\n");
                }
            });
        }).then(finish, function () { return finish("steam_launch=failed\r\n"); });
    }

    function openBigPicture(attempt) {
        var host = window.steamBigPictureHost;
        if (!host || !window.steamBigPictureBroker) {
            showBigPictureStatus("Steam Big Picture is missing from this package. Reinstall the Big Picture build.");
            return;
        }
        var games = entries;
        function currentSession() {
            return current === attempt && games === entries && !signingOut;
        }
        function installedGames() {
            if (typeof XboxProbe.Native.ProbeRunner.steamLibraryCommand === "function")
                return nativeStorage("list").then(mountedInstalls);
            return Promise.resolve(getSteamAppsFolder()).then(function (folder) {
                var installed = new Set();
                if (!folder) return installed;
                return folder.getFilesAsync().then(function (files) {
                    var manifests = new Set();
                    for (var i = 0; files && i < files.size; i++) {
                        var match = /^appmanifest_([1-9][0-9]*)\.acf$/i.exec(files.getAt(i).name);
                        if (match) manifests.add(+match[1]);
                    }
                    return Promise.all(games.filter(function (game) { return manifests.has(game.id); }).map(function (game) {
                        return readLocalInstall(game, folder).then(function (local) { if (local) installed.add(game.id); });
                    })).then(function () { return installed; });
                });
            });
        }
        function resume(appId) {
            if (currentSession()) return Promise.resolve().then(function () { return host.resume(appId); }).catch(function () {
                showBigPictureStatus("Steam Big Picture could not resume. Reopen the app to retry.");
            });
        }
        function playGame(game) {
            var resumed = false;
            function restore() {
                if (resumed) return;
                resumed = true;
                return resume(game.id);
            }
            return Promise.resolve(runGameLaunch(attempt, game, false, restore)).then(function (result) {
                if (/^steam_sdl_host_frame=presented\r?$|^steam_dos=guest-started\r?$/m.test(result)) return "presented";
                if (/^steam_launch=window-ready\r?$/m.test(result)) {
                    // Desktop Play owns its own window. Reveal Big Picture when the
                    // operating system gives the shell foreground focus again.
                    function returned() {
                        if (document.hidden) return;
                        window.removeEventListener("focus", returned);
                        document.removeEventListener("visibilitychange", returned);
                        restore();
                    }
                    window.addEventListener("focus", returned);
                    document.addEventListener("visibilitychange", returned);
                    return "window-ready";
                }
                restore();
                if (/^steam_source_check=build-mismatch\r?$/m.test(result)) return "unsupported-build";
                if (/^steam_launch=source-check-failed\r?$/m.test(result)) return "source-file-check-failed";
                if (/^steam_launch=no-license\r?$/m.test(result)) return "not-owned";
                if (/^steam_launch=not-installed\r?$/m.test(result)) return "not-installed";
                if (/^steam_launch=busy\r?$/m.test(result)) return "busy";
                if (/^steam_launch=session-lost\r?$/m.test(result)) return "signed-out";
                if (/^(?:steam_launch_prerequisite_restart=required|steam_launch=prerequisite-restart-required)\r?$/m.test(result))
                    return "prerequisite-restart-required";
                return "failed";
            }, function () { restore(); return "failed"; });
        }
        var broker = steamBigPictureBroker.create({
            current: currentSession, games: games, installedGames: installedGames, startupMovie: startupMovieState,
            steamId: function () { return XboxProbe.Native.ProbeRunner.steamSessionSteamId(); },
            isInstalled: function (game) {
                return readLocalInstall(game).then(function (local) {
                    if (currentSession()) game.installed = local;
                    return local;
                });
            },
            busy: function () {
                return !!transfer || launching || restoring || !document.getElementById("sdl-game").hidden ||
                    !!document.getElementById("xcom-game");
            },
            install: startDownload, play: playGame, signOut: signOutCurrent, storage: nativeStorage,
            supportsCloudBackup: function (appId) {
                return typeof XboxProbe.Native.ProbeRunner.steamCloudSnapshot === "function" &&
                    steamCloud.supported(appId, attempt.cloudTrialApp);
            },
            supportsCloudRestore: function (appId) {
                return typeof XboxProbe.Native.ProbeRunner.restoreSteamCloud === "function" && steamCloud.canRestore(appId);
            },
            cloudRestore: function (appId) { return runCloudRestore(appId, false); },
            cloudBackup: function (appId, download) {
                if (!download) return XboxProbe.Native.ProbeRunner.steamCloudSnapshot(appId, false);
                return runCloudAction(appId, "snapshot", function () {
                    return XboxProbe.Native.ProbeRunner.steamCloudSnapshot(appId, true);
                });
            }
        });
        if (typeof XboxProbe.Native.ProbeRunner.steamCloudSnapshot === "function") {
            checkCloudTrial(attempt, function () {
                if (currentSession() && attempt.cloudTrialApp && host.catalogChanged) host.catalogChanged();
            });
        }
        function failed() {
            if (currentSession()) showBigPictureStatus("Steam Big Picture could not open. Reopen the app to retry.");
        }
        // Only the explicitly signed migration package requests the one-time bulk move.
        function migrateLegacyLibrary() {
            var storage = Windows.Storage;
            var pkg = Windows.ApplicationModel.Package.current;
            var values = storage.ApplicationData.current.localSettings.values;
            var key = "steamLegacyLibraryMigration";
            return pkg.installedLocation.tryGetItemAsync("steam-migrate-legacy-library.txt").then(function (marker) {
                if (!marker || !currentSession() || (values.hasKey(key) && values.lookup(key) === pkg.id.fullName)) return;
                showBigPictureStatus("Moving existing Steam games to internal storage…");
                return broker.storage("migrate", "").then(function (result) {
                    if (result.ok) values.insert(key, pkg.id.fullName);
                    return broker.storage("list", "").then(function (state) {
                        result.defaultDrive = state.defaultId;
                        result.libraries = state.folders.map(function (folder) {
                            return {drive: folder.id, installedGames: folder.apps.length,
                                capacity: folder.totalBytes, freeBytes: folder.freeBytes};
                        });
                    }).catch(function () {}).then(function () {
                        return storage.ApplicationData.current.localFolder.createFileAsync(
                            "steam-library-migration.json", storage.CreationCollisionOption.replaceExisting
                        );
                    }).then(function (file) { return storage.FileIO.writeTextAsync(file, JSON.stringify(result) + "\n"); });
                });
            });
        }

        return Promise.resolve().then(migrateLegacyLibrary).catch(function () {
            // Failure to run the optional migration must not prevent sign-in.
        }).then(function () {
            return host.open(broker, failed, attempt.startup);
        }).then(function () {
            if (!currentSession()) return;
            showBigPictureStatus("");
            if (attempt.prerequisitePlay) return host.playConfiguredTrial(attempt.prerequisitePlay.appId);
            var storage = Windows.Storage;
            var packageInfo = Windows.ApplicationModel.Package.current;
            var key = "steamBigPictureLaunchProbePackage";
            return Promise.resolve().then(function () {
                return packageInfo.installedLocation.tryGetItemAsync("steam-launch-via-big-picture.txt");
            }).then(function (file) { return file ? storage.FileIO.readTextAsync(file) : ""; })
                .then(function (text) {
                    if (!text || !currentSession()) return;
                    var config = steamGameLaunch.parseTrial(text);
                    if (!config || config.install || config.repeat) return;
                    var values = storage.ApplicationData.current.localSettings.values;
                    if (values.hasKey(key) && values.lookup(key) === packageInfo.id.fullName) return;
                    values.insert(key, packageInfo.id.fullName);
                    return Promise.resolve(attempt.catalogUpdate).then(function () {
                        if (currentSession()) return host.playConfiguredTrial(config.appId);
                    });
                }).catch(function () { /* The optional trial cannot block the signed-in library. */ });
        }, failed);
    }

    function completeLibrary(attempt, launchOnly) {
        var storage = Windows.Storage;
        var packageInfo = Windows.ApplicationModel.Package.current;
        var values = storage.ApplicationData.current.localSettings.values;
        var versionKey = "steamLaunchProbePackage";
        var complete = "status=steam-core-complete\r\n";
        function save(checkpoint) {
            return storage.FileIO.writeTextAsync(attempt.file, attempt.libraryReport + checkpoint);
        }

        function launchTrial(game) {
            if (!launchOnly) return runGameLaunch(attempt, game, true);
            var closed;
            var stopped = new Promise(function (resolve) { closed = resolve; });
            return runGameLaunch(attempt, game, false, closed).then(function (result) {
                if (!/^steam_sdl_host_frame=presented\r?$/m.test(result)) return result;
                // The first frame writes the launch report while the game owns
                // the primary window. Open the Steam canvas after panel cleanup.
                return stopped.then(function () { return result; });
            });
        }

        function runConfiguredTrial(file) {
            if (!file) return save(complete);
            return storage.FileIO.readTextAsync(file).then(function (text) {
                var config = steamGameLaunch.parseTrial(text);
                if (!config) return save("steam_launch=invalid-game\r\n" + complete);
                if (!config.repeat) {
                    if (values.hasKey(versionKey) && values.lookup(versionKey) === packageInfo.id.fullName) return save(complete);
                    values.insert(versionKey, packageInfo.id.fullName);
                }
                var game = entries.filter(function (entry) { return entry.id === config.appId; })[0];
                if (!game) return save("steam_launch=game-unavailable\r\n" + complete);
                if (!config.install) return launchTrial(game);
                return save("status=steam-game-install-checking\r\n").then(function () {
                    return checkLocalInstall(game);
                }).then(function (installed) {
                    if (installed) return "already-installed";
                    return save("status=steam-game-installing\r\n").then(function () {
                        return startDownload(game);
                    });
                }).then(function (stage) {
                    attempt.libraryReport += "steam_launch_install=" + stage + "\r\n";
                    if (stage !== "installed" && stage !== "already-installed") return save(complete);
                    return launchTrial(game);
                });
            });
        }

        if (launchOnly) {
            return packageInfo.installedLocation.tryGetItemAsync("steam-launch-app.txt").then(function (file) {
                if (file) return Promise.resolve(attempt.catalogUpdate).then(function () {
                    if (current === attempt && !signingOut) return runConfiguredTrial(file);
                });
            });
        }
        return packageInfo.installedLocation.tryGetItemAsync("steam-cloud-preview.txt").then(function (preview) {
            if (preview) {
                return runCloudRestore(646570, true).then(function (result) {
                    return save("steam_cloud_preview=" + result + "\r\n" + complete);
                });
            }
            return packageInfo.installedLocation.tryGetItemAsync("steam-launch-app.txt").then(runConfiguredTrial);
        }).then(null, function () { return save("steam_launch_config=unavailable\r\n" + complete); });
    }

    function runCloudRestore(appId, preview) {
        return runCloudAction(appId, preview ? "restore-preview" : "restore", function () {
            return XboxProbe.Native.ProbeRunner.restoreSteamCloud(appId, preview);
        });
    }

    function runCloudAction(appId, action, operation) {
        var storage = Windows.Storage;
        var prefix = "steam_cloud_run_id=" + Date.now() + "\r\nsteam_cloud_app_id=" + appId +
            "\r\nsteam_cloud_action=" + action + "\r\n";
        var report;
        function write(checkpoint) {
            if (!report) return Promise.resolve();
            return Promise.resolve(storage.FileIO.writeTextAsync(report,
                prefix + "steam_cloud_status=" + checkpoint + "\r\n")).then(null, function () {});
        }
        return Promise.resolve(storage.ApplicationData.current.localFolder.createFileAsync(
            "steam-cloud-report.txt", storage.CreationCollisionOption.replaceExisting
        )).then(function (file) {
            report = file;
            return write("checking");
        }, function () {}).then(operation).then(function (result) {
            return write(result).then(function () { return result; });
        }, function () {
            return write("failed").then(function () { return "failed"; });
        });
    }

    function saveLibraryInventory(attempt) {
        var storage = Windows.Storage;
        return Windows.ApplicationModel.Package.current.installedLocation
            .tryGetItemAsync("steam-library-inventory.txt").then(function (marker) {
                if (!marker) return "";
                return Promise.resolve(attempt.catalogUpdate).then(function () {
                    if (current !== attempt || signingOut) return "";
                    var games = entries.map(function (entry) { return { id: entry.id, name: entry.name }; });
                    return storage.ApplicationData.current.localFolder.createFileAsync("steam-library-inventory.json",
                        storage.CreationCollisionOption.replaceExisting).then(function (file) {
                        return storage.FileIO.writeTextAsync(file, JSON.stringify(games) + "\r\n");
                    }).then(function () { return "steam_library_inventory=saved\r\n"; });
                });
            }).then(null, function () { return "steam_library_inventory=unavailable\r\n"; });
    }

    function completeCatalog(attempt, games) {
        var runner = XboxProbe.Native.ProbeRunner;
        var owner;
        return Promise.resolve().then(function () {
            owner = runner.steamSessionSteamId();
            if (owner) return runner.completeSteamCatalog();
        }).then(function (payload) {
            if (!payload || current !== attempt || games !== entries || signingOut || runner.steamSessionSteamId() !== owner) return;
            var ids = new Set(games.map(function (game) { return game.id; }));
            var additions = JSON.parse(payload);
            additions.forEach(function (game) {
                if (ids.has(game.id)) return;
                ids.add(game.id);
                games.push(game);
            });
            games.sort(function (a, b) { return a.name.localeCompare(b.name); });
            attempt.startup.mark("catalog_enriched");
            var host = window.steamBigPictureHost;
            if (host && host.catalogChanged) host.catalogChanged();
        }).catch(function () { /* The already verified initial catalog is still usable. */ });
    }

    function finishNative(attempt, payload) {
        attempt.startup.mark("native_signin_returned");
        var reportRead = Windows.Storage.FileIO.readTextAsync(attempt.file);
        if (bigPictureMode && payload) {
            reportRead = Promise.resolve(reportRead).catch(function () { return attempt.prefix; });
        }
        return reportRead.then(function (report) {
            attempt.startup.mark("signin_report_read");
            if (payload) {
                entries = JSON.parse(payload);
                entries.sort(function (a, b) { return a.name.localeCompare(b.name); });
                attempt.startup.mark("catalog_parsed");
                if (attempt.earlyCatalog) attempt.catalogUpdate = completeCatalog(attempt, entries);
                signin.hidden = true;
                if (bigPictureMode) {
                    playStartupMovie(attempt.clientSetup);
                } else {
                    libraryCount.textContent = entries.length + (entries.length === 1 ? " game" : " games");
                    search.value = "";
                    renderList();
                    library.hidden = false;
                    if ("gamepadInputEmulation" in navigator) navigator.gamepadInputEmulation = "keyboard";
                    (list.firstElementChild || search).focus();
                }
                attempt.done = true;
                attempt.client.close();
                var recovery = pendingPrerequisitePlay;
                pendingPrerequisitePlay = null;
                var recoveryGame;
                if (recovery && XboxProbe.Native.ProbeRunner.steamSessionSteamId() === recovery.account) {
                    recoveryGame = entries.find(function (entry) { return entry.id === recovery.appId && entry.game; });
                    if (recoveryGame) attempt.prerequisitePlay = recovery;
                }
                if (report.indexOf("steam_session_cache=unavailable\r\n") >= 0) {
                    downloadStatus.textContent = "This Xbox could not save the Steam sign-in.";
                }
                if (bigPictureMode) {
                    attempt.libraryReport = report.replace("status=steam-library-rendering\r\n",
                        "steam_library_provider=big-picture\r\n");
                    function openLibrary() { return openBigPicture(attempt); }
                    return saveLibraryInventory(attempt).then(function (checkpoint) {
                        attempt.startup.mark("inventory_export_finished");
                        attempt.libraryReport += checkpoint;
                        return Windows.Storage.FileIO.writeTextAsync(attempt.file,
                            attempt.libraryReport + "status=steam-core-complete\r\n").then(function () {
                                attempt.startup.mark("signin_report_written");
                                if (!recoveryGame) return completeLibrary(attempt, true);
                            }).then(openLibrary, openLibrary);
                    });
                }
                attempt.libraryReport = report.replace("status=steam-library-rendering\r\n", "steam_library_rendered=yes\r\n");
                return saveLibraryInventory(attempt).then(function (checkpoint) {
                    attempt.libraryReport += checkpoint;
                    return recoveryGame ? runGameLaunch(attempt, recoveryGame) : completeLibrary(attempt);
                });
            } else if (report.indexOf("steam_signin=authenticated\r\n") >= 0) {
                finish(attempt, "Steam approved sign-in. The library did not finish loading.");
            } else {
                finish(attempt, "Steam Guard approved the request. The native client did not complete sign-in.");
            }
        });
    }

    function submitApproval(attempt, reply) {
        var claims = steamTokenClaims(reply.refresh_token);
        var optedIn = remember.checked;
        clearCode();
        cancel.hidden = true;
        rememberRow.hidden = true;
        status.textContent = "Connecting to Steam and reading your library…";
        var approved = attempt.prefix + "steam_approval=received\r\n";
        var operation = XboxProbe.Native.ProbeRunner.runSteamSignIn(
            attempt.file, approved, reply.account_name, reply.refresh_token, claims.id, optedIn, claims.expiry
        );
        return operation.then(function (payload) { return finishNative(attempt, payload); });
    }

    var downloadMessages = {
        "starting": "Preparing the download",
        "queued": "Queued in Steam",
        "resuming": "Steam is retrying the paused download",
        "paused": "Steam reports the download is paused",
        "downloading": "Downloading from Steam",
        "staging": "Writing game files",
        "installed": "Download complete",
        "stalled": "Steam stopped reporting progress",
        "session-lost": "Steam disconnected. Sign in again to retry",
        "no-license": "Steam could not confirm access to this game",
        "library-folder-error": "Steam could not open this Xbox storage folder",
        "install-rejected": "Steam declined the download",
        "install-path-error": "Steam reported a different install location",
        "prerequisite-restart-required": "Reopen GabeBox after Steam shared component setup",
        "interrupted": "Download monitoring stopped on sign-out"
    };

    function storageCheckpoint(stage) {
        try {
            return XboxProbe.Native.ProbeRunner.steamStorageInfo().replace(/^(?=\w)/gm, "steam_storage_" + stage + "_");
        } catch (error) {
            return "steam_storage_" + stage + "_error=unavailable\r\n";
        }
    }

    function downloadProgress(checkpoint, previous) {
        var fields = {
            bytes_downloaded: "downloaded", bytes_to_download: "downloadTotal",
            bytes_staged: "staged", bytes_to_stage: "stagingTotal",
            network_bytes_per_second: "networkBytesPerSecond", disk_bytes_per_second: "diskBytesPerSecond"
        };
        var measurement = /^steam_download_measurement=(steam|manifest|unavailable)\r?$/m.exec(checkpoint);
        var counts = measurement ? {measurement: measurement[1]} : Object.assign({}, previous);
        if (/^steam_download_depot_activity=observed\r?$/m.test(checkpoint)) counts.depotActivity = true;
        var lines = /^steam_download_(\w+)=(\d+)\r?$/gm;
        for (var match; (match = lines.exec(checkpoint));) {
            if (!Object.prototype.hasOwnProperty.call(fields, match[1])) continue;
            if (counts.measurement === "unavailable" && match[1].indexOf("bytes_") === 0) continue;
            var value = Number(match[2]);
            if (Number.isSafeInteger(value)) counts[fields[match[1]]] = value;
        }
        return Object.keys(counts).length ? counts : undefined;
    }

    function updateDownload(job, checkpoint) {
        if (transfer !== job) return;
        var firstLineEnd = checkpoint.indexOf("\r\n");
        var firstLine = firstLineEnd < 0 ? checkpoint : checkpoint.slice(0, firstLineEnd);
        var parts = /^(\w+(?:-\w+)*)(?::(-?\d+))?$/.exec(firstLine);
        var stage = parts ? parts[1] : "failed";
        var detail = parts ? parts[2] : "";
        var active = stage === "starting" || stage === "queued" || stage === "resuming" ||
            stage === "paused" || stage === "downloading" || stage === "staging";
        if (checkpoint !== job.last) {
            job.last = checkpoint;
            var counts = downloadProgress(checkpoint, job.counts);
            if (stage !== "installed" || !counts || counts.measurement !== "unavailable") job.counts = counts;
            if (job.progress && (active || stage === "installed")) job.progress(stage, job.counts);
            var message = downloadMessages[stage] || "Steam could not start or track the download";
            if ((stage === "downloading" || stage === "staging") && job.counts && job.counts.measurement === "unavailable") {
                message = job.counts.depotActivity ? "Steam is processing depot files. Byte progress is temporarily unavailable" :
                    "Waiting for Steam to report byte progress";
            }
            downloadStatus.textContent = job.entry.name + " · " + message;
            if (job.file) {
                var report = job.prefix + "steam_download=" + stage + "\r\n";
                if (detail) {
                    var metric = stage === "install-rejected" || stage === "library-folder-error" ? "result" : "state";
                    report += "steam_download_" + metric + "=" + detail + "\r\n";
                }
                if (firstLineEnd >= 0) report += checkpoint.slice(firstLineEnd + 2);
                if (!active) report += storageCheckpoint("after");
                report += "status=steam-download-" + (active ? "in-progress" : "complete") + "\r\n";
                var write = function () { return Windows.Storage.FileIO.writeTextAsync(job.file, report); };
                job.write = job.write ? job.write.then(write, write) : write();
                job.write.done(null, function () {});
            }
        }
        if (active) return;
        clearTimeout(job.timer);
        if (stage === "installed") job.entry.installed = true;
        transfer = null;
        select(selected);
        if (job.write) {
            job.write.then(function () { job.complete(stage); }, function () { job.complete(stage); });
        } else {
            job.complete(stage);
        }
    }

    function pollDownload(job) {
        if (transfer !== job) return;
        try {
            updateDownload(job, XboxProbe.Native.ProbeRunner.steamDownloadStatus());
        } catch (error) {
            updateDownload(job, "failed");
        }
        if (transfer === job) job.timer = setTimeout(function () { pollDownload(job); }, 2000);
    }

    function startDownload(entry, progress) {
        if (transfer || launching || restoring) return Promise.resolve("busy");
        if (!entry || !entry.game) return Promise.resolve("game-unavailable");
        if (entry.installed) return Promise.resolve("already-installed");
        var job = { entry: entry, id: Date.now(), progress: progress };
        var completion = new Promise(function (resolve) { job.complete = resolve; });
        transfer = job;
        updateActions();
        signOut.disabled = true;
        updateDownload(job, "starting");
        Windows.Storage.ApplicationData.current.localFolder.createFileAsync(
            "steam-download-report.txt", Windows.Storage.CreationCollisionOption.replaceExisting
        ).then(function (file) {
            job.file = file;
            job.prefix = "probe=steam-download\r\nrun_id=" + job.id + "\r\nsteam_download_app_id=" +
                job.entry.id + "\r\n" + storageCheckpoint("before");
            return Windows.Storage.FileIO.writeTextAsync(file, job.prefix +
                "steam_download=starting\r\nstatus=steam-download-in-progress\r\n");
        }).then(function () {
            return XboxProbe.Native.ProbeRunner.queueSteamDownload(job.entry.id);
        }).done(function (checkpoint) {
            signOut.disabled = false;
            updateDownload(job, checkpoint);
            if (transfer === job) job.timer = setTimeout(function () { pollDownload(job); }, 1000);
        }, function () {
            signOut.disabled = false;
            updateDownload(job, "failed");
        });
        return completion;
    }

    function schedulePoll(attempt, challenge) {
        if (current !== attempt || attempt.done) return;
        if (Date.now() >= attempt.deadline) {
            finish(attempt, "The code expired. Get a new code to try again.", "steam_approval=expired");
            return;
        }

        var interval = Math.max(2, Number(challenge.interval) || 5) * 1000;
        attempt.timer = setTimeout(function () {
            var message = String.fromCharCode(8) + unsignedVarint(String(challenge.client_id)) +
                byteString(18, atob(challenge.request_id));
            steamRequest(attempt.client, "PollAuthSessionStatus", message).then(function (reply) {
                if (current !== attempt || attempt.done) return;
                if (reply.refresh_token && reply.account_name) return submitApproval(attempt, reply);
                if (reply.new_challenge_url) showCode(reply.new_challenge_url);
                if (reply.new_client_id) challenge.client_id = reply.new_client_id;
                schedulePoll(attempt, challenge);
            }).done(null, function () {
                finish(attempt, "Steam could not finish this sign-in. Get a new code to retry.", "steam_signin=failed");
            });
        }, interval);
    }

    function prepareQr(attempt) {
        attempt.deadline = Date.now() + 150000;
        status.textContent = "Preparing Steam Guard sign-in…";
        return Windows.Storage.FileIO.writeTextAsync(attempt.file,
            attempt.prefix + "status=steam-approval-starting\r\n").then(function () {
            var name = "Xbox Dev Mode Steam client";
            var device = byteString(10, name) + String.fromCharCode(16, 1);
            return steamRequest(attempt.client, "BeginAuthSessionViaQR", byteString(26, device));
        }).then(function (challenge) {
            if (!challenge || !challenge.client_id || typeof challenge.request_id !== "string") {
                throw new Error("Incomplete Steam Guard challenge");
            }
            showCode(challenge.challenge_url);
            status.textContent = "Scan this code with Steam Guard in the Steam Mobile app, then approve this Xbox.";
            cancel.hidden = false;
            rememberRow.hidden = false;
            remember.focus();
            return Windows.Storage.FileIO.writeTextAsync(attempt.file, attempt.prefix +
                "steam_qr_challenge=displayed\r\nstatus=steam-approval-ready\r\n").then(function () {
                schedulePoll(attempt, challenge);
            });
        });
    }

    // A published package carries no Valve files. On first launch the native host
    // downloads Valve's pinned client from Valve's CDN, checks every archive and
    // library against its SHA-256 pin, and only then exposes it. Development
    // packages that still carry the client report "packaged" and skip the download.
    function prepareSteamClient(attempt) {
        var runner = XboxProbe.Native.ProbeRunner;
        if (typeof runner.prepareSteamClient !== "function") return true;
        function show(message) {
            status.textContent = message;
            if (bigPictureMode) showBigPictureStatus(message);
        }
        var shown = -1;
        var fileIO = Windows.Storage.FileIO;
        return fileIO.writeTextAsync(attempt.file, attempt.prefix + "status=steam-client-preparing\r\n").then(function () {
            // The native operation reports its percentage through a polled
            // counter; WWAHost never completed a progress-reporting operation.
            var poll = typeof runner.steamClientSetupProgress === "function" ? setInterval(function () {
                var percent = runner.steamClientSetupProgress();
                if (percent === shown || percent <= 0 || percent >= 100) return;
                shown = percent;
                show("Downloading Steam from Valve… " + percent + "%");
            }, 500) : 0;
            function stop(value) {
                if (poll) clearInterval(poll);
                return value;
            }
            return runner.prepareSteamClient().then(stop, function (error) {
                stop();
                throw error;
            });
        }).then(function (result) {
            if (bigPictureMode) showBigPictureStatus("");
            attempt.clientSetup = result;
            attempt.prefix += "steam_client_setup=" + result + "\r\n";
            if (result === "packaged" || result === "ready") {
                return fileIO.writeTextAsync(attempt.file, attempt.prefix + "status=steam-session-checking\r\n")
                    .then(function () { return true; });
            }
            finish(attempt, "Steam could not be downloaded from Valve. Check the network connection and try again.",
                "steam_client_setup_status=failed");
            return false;
        }, function (error) {
            if (bigPictureMode) showBigPictureStatus("");
            finish(attempt, "Steam could not be downloaded from Valve. Check the network connection and try again.",
                "steam_client_setup=failed" + errorCheckpoint("steam_client_setup_hresult", error));
            return false;
        });
    }

    function start(freshCode) {
        if (current && !current.done) return;
        var clock = window.performance && typeof window.performance.now === "function" ?
            function () { return window.performance.now(); } : Date.now;
        var started = clock(), startupMarks = Object.create(null);
        retry.hidden = true;
        remember.checked = false;
        status.textContent = "Checking for a saved Steam session…";
        var attempt = {
            client: httpClient(),
            prefix: "probe=steam-signin\r\nrun_id=" + Date.now() + "\r\n",
            startup: {
                marks: startupMarks,
                mark: function (stage) {
                    if (startupMarks[stage] === undefined) startupMarks[stage] = Math.max(0, Math.round(clock() - started));
                }
            }
        };
        current = attempt;
        Windows.Storage.ApplicationData.current.localFolder.createFileAsync(
            "probe-report.txt", Windows.Storage.CreationCollisionOption.replaceExisting
        ).then(function (file) {
            attempt.file = file;
            return Windows.Storage.FileIO.writeTextAsync(file, attempt.prefix + "status=steam-session-checking\r\n");
        }).then(function () {
            return prepareSteamClient(attempt);
        }).then(function (clientReady) {
            if (!clientReady || attempt.done) return;
            status.textContent = "Checking for a saved Steam session…";
            if (freshCode) return;
            // Have Valve's boot movie ready to start the moment the session returns.
            loadStartupMovie(attempt.clientSetup);
            try {
                attempt.startup.mark("cache_check_started");
                var runner = XboxProbe.Native.ProbeRunner;
                attempt.earlyCatalog = bigPictureMode && !pendingPrerequisitePlay &&
                    typeof runner.resumeSteamBigPictureSignIn === "function" && typeof runner.completeSteamCatalog === "function";
                var operation = attempt.earlyCatalog ? runner.resumeSteamBigPictureSignIn(attempt.file, attempt.prefix) :
                    runner.resumeSteamSignIn(attempt.file, attempt.prefix);
                return operation.then(null, function (error) {
                    var details = errorCheckpoint("steam_session_restore_hresult", error);
                    if (details) attempt.prefix += details.slice(2) + "\r\n";
                    return "fallback";
                });
            } catch (error) {
                finish(attempt, "Steam's Xbox runtime could not open. Reopen the app to retry.",
                    "steam_session_restore=unavailable" + errorCheckpoint("steam_session_restore_hresult", error));
            }
        }).then(function (payload) {
            if (attempt.done) return;
            attempt.startup.mark("cache_check_finished");
            if (payload && payload !== "fallback") return finishNative(attempt, payload);
            if (payload === "fallback") attempt.prefix += "steam_session_restore=fallback\r\n";
            stopStartupMovie();
            return prepareQr(attempt).then(null, function (error) {
                finish(attempt, "Steam could not prepare an approval code. Try again.",
                    "steam_qr_challenge=failed" + errorCheckpoint("steam_qr_hresult", error));
            });
        }).done(null, function (error) {
            finish(attempt, "Steam could not finish opening. Reopen the app to retry.",
                "steam_startup=failed" + errorCheckpoint("steam_startup_hresult", error));
        });
    }

    retry.addEventListener("click", function () { start(true); });
    cancel.addEventListener("click", function () {
        finish(current, "Sign-in cancelled.", "steam_approval=cancelled");
    });
    function activateGamepadControl(event) {
        var target = event.target;
        if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey ||
                (event.keyCode !== 142 && event.keyCode !== 195) ||
                (target.tagName !== "BUTTON" && target !== remember)) return false;
        event.preventDefault();
        if (!event.repeat && !target.hidden && !target.disabled) target.click();
        return true;
    }
    signin.addEventListener("keydown", activateGamepadControl);
    search.addEventListener("input", renderList);
    list.addEventListener("focusin", function (event) {
        if (event.target.entry) select(event.target);
    });
    list.addEventListener("click", function (event) {
        var button = event.target.entry ? event.target : event.target.parentElement;
        if (!button || !button.entry) return;
        select(button);
        var action = primaryAction();
        if (!action.hidden && !action.disabled) action.focus();
    });
    // EdgeHTML can emit arrow keys, Navigation keys, or gamepad virtual keys.
    var directions = {
        37: "left", 140: "left", 205: "left", 214: "left",
        38: "up", 138: "up", 203: "up", 211: "up",
        39: "right", 141: "right", 206: "right", 213: "right",
        40: "down", 139: "down", 204: "down", 212: "down"
    };
    library.addEventListener("keydown", function (event) {
        var target = event.target;
        var key = event.keyCode;
        if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
        if (activateGamepadControl(event)) return;
        var direction = directions[key];
        var next;
        if (key === 27 || key === 143 || key === 196) {
            if (target === search) return;
            if (!cloudPanel.hidden && (target === cloudRestore || target === cloudBackup || target === cloudSaves) && !restoring) {
                closeCloudSaves();
                next = cloudSaves;
            } else {
                next = target.entry ? search : (selected || search);
            }
        } else if (!direction) {
            return;
        } else if (target === search) {
            if (direction === "up") next = signOut;
            else if (direction === "down") next = list.firstElementChild;
            else return; // Keep horizontal caret movement and native search input.
        } else if (target === signOut) {
            if (direction === "down" || direction === "left") next = search;
        } else if (target.entry) {
            next = libraryNavigation.adjacent(list.children, target, direction);
            if (!next && direction === "up") next = search;
            if (!next && direction === "right") next = primaryAction();
        } else if (target === play || target === download) {
            if (direction === "left") next = selected;
            if (direction === "up") next = signOut;
            if (direction === "down") next = cloudSaves;
        } else if (target === cloudSaves) {
            if (direction === "left") next = selected;
            if (direction === "up") next = primaryAction();
            if (direction === "down" && !cloudPanel.hidden) next = firstCloudAction();
        } else if (target === cloudBackup) {
            if (direction === "left" || direction === "up") next = cloudSaves;
            if (direction === "down") next = cloudRestore;
        } else if (target === cloudRestore) {
            if (direction === "left") next = cloudSaves;
            if (direction === "up") next = firstCloudAction() === cloudRestore ? cloudSaves : firstCloudAction();
        } else {
            return;
        }
        event.preventDefault();
        if (next && !next.hidden && !next.disabled) next.focus();
    });
    download.addEventListener("click", function () {
        if (selected) startDownload(selected.entry);
    });
    play.addEventListener("click", function () {
        if (selected && selected.entry.installed) runGameLaunch(current, selected.entry);
    });
    cloudSaves.addEventListener("click", function () {
        if (cloudSaves.disabled) return;
        if (!cloudPanel.hidden) {
            closeCloudSaves();
            return;
        }
        cloudPanel.hidden = false;
        cloudSaves.setAttribute("aria-expanded", "true");
        firstCloudAction().focus();
        refreshCloudBackups(selected && selected.entry);
    });
    function startCloudAction(button, action, operation) {
        var entry = selected && selected.entry;
        if (!entry || cloudPanel.hidden || button.disabled) return;
        restoring = true;
        signOut.disabled = true;
        cloudStatus.textContent = "Downloading Steam Cloud saves…";
        updateActions();
        function done(result) {
            restoring = false;
            signOut.disabled = false;
            updateActions();
            if (selected && selected.entry === entry && !cloudPanel.hidden) {
                cloudStatus.textContent = steamCloud.message(result);
                if (action === "snapshot") {
                    refreshCloudBackups(entry);
                    button.focus();
                } else {
                    play.focus();
                }
            }
        }
        runCloudAction(entry.id, action, function () { return operation(entry.id); }).then(done, function () { done("failed"); });
    }
    cloudRestore.addEventListener("click", function () {
        startCloudAction(cloudRestore, "restore", function (appId) {
            return XboxProbe.Native.ProbeRunner.restoreSteamCloud(appId, false);
        });
    });
    if (cloudBackup) cloudBackup.addEventListener("click", function () {
        startCloudAction(cloudBackup, "snapshot", function (appId) {
            return XboxProbe.Native.ProbeRunner.steamCloudSnapshot(appId, true);
        });
    });
    function signOutCurrent() {
        if (signingOut || restoring) return Promise.resolve("busy");
        signingOut = true;
        if (transfer) updateDownload(transfer, "interrupted");
        launching = true;
        signOut.disabled = true;
        downloadStatus.textContent = "Signing out of Steam…";
        updateActions();
        function endSignOut(cleared) {
            signingOut = false;
            launching = false;
            signOut.disabled = false;
            entries = [];
            renderList();
            if (originalInputMode !== undefined) navigator.gamepadInputEmulation = bigPictureMode ? "keyboard" : originalInputMode;
            library.hidden = true;
            signin.hidden = false;
            if (bigPictureMode) showBigPictureStatus("");
            downloadStatus.textContent = "";
            status.textContent = cleared ? "Signed out of Steam." : "Could not confirm removal of the saved Steam session.";
            retry.hidden = false;
            retry.focus();
            return "signed-out";
        }
        return Promise.resolve().then(function () { return XboxProbe.Native.ProbeRunner.signOutSteam(); })
            .then(endSignOut, function () { return endSignOut(false); });
    }
    signOut.addEventListener("click", signOutCurrent);
    start();
})();
