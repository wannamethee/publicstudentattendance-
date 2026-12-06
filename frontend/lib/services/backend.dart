// Which server the app talks to, when there are two (failover.py on the server side): the cloud server normally,
// the school PC while the cloud is down. Only one of them answers at a time; the other answers 503
// {"standby": true, "active_url": ...}. FailoverClient sees that and moves every following request over.
//
// The page itself can live on a third site (Cloudflare Pages): then the servers are on another site, the login
// cookie does not travel, and every URL carries the login token as a path prefix  /_t/<token>/api/...
// (the server turns it back into the login; the same as the ?access_token= links that already open in new tabs).
// When the page is opened from a server directly, nothing changes: same site, cookie, no prefix.
import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

class Backend {
  static final List<String> _urls = [];
  static String _current = '';
  static String? _token;
  static http.Client _raw = http.Client(); // created before runWithClient: a plain client, not FailoverClient

  /// Shown on the screen while the app moves to the other server (null = not moving).
  static final ValueNotifier<String?> switching = ValueNotifier<String?>(null);

  static String get pageOrigin =>
      (kIsWeb && Uri.base.origin.isNotEmpty && !Uri.base.origin.startsWith('file:'))
          ? Uri.base.origin
          : 'http://localhost:8000';

  static String get current => _current.isEmpty ? pageOrigin : _current;
  static List<String> get urls => List.unmodifiable(_urls);
  static bool get crossOrigin => current != pageOrigin;
  static bool get hasToken => _token != null && _token!.isNotEmpty;

  /// What every URL is built on (ApiService.baseUrl).
  static String get base =>
      (crossOrigin && hasToken) ? '$current/_t/${Uri.encodeComponent(_token!)}' : current;

  static String _clean(String u) => u.trim().replaceAll(RegExp(r'/+$'), '');

  static void _remember(String? u) {
    if (u == null || u.trim().isEmpty) return;
    final c = _clean(u);
    if (!c.startsWith('http')) return;
    if (!_urls.contains(c)) _urls.add(c);
  }

  /// Once, before runApp: the server list (backends.json next to the page, if there is one), the saved login token
  /// and the server that answered last time.
  static Future<void> init({http.Client? rawClient}) async {
    if (rawClient != null) _raw = rawClient;
    SharedPreferences? prefs;
    try {
      prefs = await SharedPreferences.getInstance();
      _token = prefs.getString('sgs_token');
    } catch (_) {}
    try {
      final r = await _raw
          .get(Uri.base.resolve('backends.json').replace(queryParameters: {'t': '${DateTime.now().millisecondsSinceEpoch}'}))
          .timeout(const Duration(seconds: 5));
      if (r.statusCode == 200) {
        final j = jsonDecode(utf8.decode(r.bodyBytes));
        for (final u in (j['backends'] as List? ?? const [])) {
          _remember(u?.toString());
        }
      }
    } catch (_) {}
    if (_urls.isEmpty) _remember(pageOrigin); // opened from a server: that server first
    final last = prefs?.getString('sgs_backend');
    _current = (last != null && _urls.contains(last)) ? last : _urls.first;
    if (_urls.length > 1 || _current != pageOrigin) {
      // ask the chosen one; if it is not the active server, go to the one that is
      final active = await _activeFrom(_current);
      if (active == null || active != _current) {
        final found = await findServing();
        if (found != null) await use(found);
      }
    }
  }

  static Future<void> use(String url) async {
    _remember(url);
    _current = _clean(url);
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString('sgs_backend', _current);
    } catch (_) {}
  }

  static Future<void> setToken(String? token) async {
    _token = (token == null || token.isEmpty) ? null : token;
    try {
      final prefs = await SharedPreferences.getInstance();
      if (_token == null) {
        await prefs.remove('sgs_token');
      } else {
        await prefs.setString('sgs_token', _token!);
      }
    } catch (_) {}
  }

  /// The URL of the server that says it is active, as seen from [url] (and learn both addresses on the way).
  static Future<String?> _activeFrom(String url) async {
    try {
      final r = await _raw.get(Uri.parse('$url/api/v1/server-status'),
          headers: isNgrok(Uri.parse(url).host) ? ngrokSkip : null).timeout(const Duration(seconds: 8));
      if (r.statusCode != 200) return null;
      final j = jsonDecode(utf8.decode(r.bodyBytes)) as Map<String, dynamic>;
      if (j['failover'] != true) return url; // a single server: it is the one
      _remember(j['url_cloud']?.toString());
      _remember(j['url_school']?.toString());
      if (j['serving'] == true) return url;
      final active = j['active']?.toString();
      final u = active == null ? null : j['url_$active']?.toString();
      return (u == null || u.isEmpty) ? null : _clean(u);
    } catch (_) {
      return null;
    }
  }

  /// Ask every known server which one answers now. Null when none does (both down, or a switch is under way).
  static Future<String?> findServing({String? except}) async {
    final order = [..._urls]..sort((a, b) => a == except ? 1 : (b == except ? -1 : 0));
    for (final u in order) {
      final a = await _activeFrom(u);
      if (a != null && await _activeFrom(a) == a) return a;
    }
    return null;
  }

  /// Rebuild a request URL on the current server (path and query kept, old token prefix dropped).
  static Uri rebase(Uri old) {
    var path = old.path;
    final m = RegExp(r'^/_t/[^/]+').firstMatch(path);
    if (m != null) path = path.substring(m.end);
    final query = old.hasQuery ? '?${old.query}' : '';
    return Uri.parse('$base$path$query');
  }

  /// ngrok's free plan answers a browser with a warning page unless this header is sent (checked 5 Dec 2026 on the
  /// school's link: fetch without it fails, with it the API answers, preflight included).
  static bool isNgrok(String host) =>
      host.endsWith('.ngrok-free.dev') || host.endsWith('.ngrok-free.app') || host.endsWith('.ngrok.io') ||
      host.endsWith('.ngrok.app') || host.endsWith('.ngrok.dev');

  static const Map<String, String> ngrokSkip = {'ngrok-skip-browser-warning': '1'};

  /// For Image.network: with headers the picture is fetched like an API call (so the ngrok header goes along)
  /// instead of by an <img> tag; null keeps Flutter's normal way everywhere else.
  static Map<String, String>? get imageHeaders => isNgrok(Uri.parse(current).host) ? ngrokSkip : null;

  static bool isOurs(Uri u) {
    final o = u.origin;
    return o == pageOrigin || _urls.contains(o);
  }
}

/// Every http call of the app goes through this (main.dart: http.runWithClient). When the answer says "standby",
/// or the server cannot be reached, it finds the active server, switches to it and sends the request again when that
/// is safe: a standby answer means nothing was done; after a network error only reads are repeated.
class FailoverClient extends http.BaseClient {
  FailoverClient(this._inner);
  final http.Client _inner;
  Future<String?>? _finding;

  Future<String?> _switch({String? hint}) {
    return _finding ??= () async {
      Backend.switching.value = 'กำลังเชื่อมต่อเครื่องที่ทำงานอยู่...';
      try {
        String? target = hint;
        if (target != null && await Backend._activeFrom(target) != target) target = null;
        target ??= await Backend.findServing(except: Backend.current);
        if (target != null && target != Backend.current) await Backend.use(target);
        return target;
      } finally {
        Backend.switching.value = null;
        _finding = null;
      }
    }();
  }

  static http.BaseRequest? _copy(http.BaseRequest r, Uri url) {
    if (r is! http.Request) return null; // a multipart upload cannot be read twice: the user presses again
    final c = http.Request(r.method, url)
      ..headers.addAll(r.headers)
      ..headers.addAll(Backend.isNgrok(url.host) ? Backend.ngrokSkip : const {})
      ..followRedirects = r.followRedirects
      ..maxRedirects = r.maxRedirects
      ..persistentConnection = r.persistentConnection
      ..bodyBytes = r.bodyBytes;
    return c;
  }

  @override
  Future<http.StreamedResponse> send(http.BaseRequest request) async {
    if (Backend.isNgrok(request.url.host)) request.headers.addAll(Backend.ngrokSkip);
    if (!Backend.isOurs(request.url)) return _inner.send(request);
    final retry = _copy(request, request.url);
    final safeToRepeat = request.method == 'GET' || request.method == 'HEAD';
    http.StreamedResponse resp;
    try {
      resp = await _inner.send(request);
    } catch (e) {
      final before = Backend.current;
      final target = await _switch();
      if (target != null && target != before && retry != null && safeToRepeat) {
        return _inner.send(_copy(retry, Backend.rebase(retry.url))!);
      }
      rethrow;
    }
    if (resp.statusCode != 503) return resp;
    final bytes = await resp.stream.toBytes();
    Map<String, dynamic>? j;
    try {
      j = jsonDecode(utf8.decode(bytes)) as Map<String, dynamic>;
    } catch (_) {}
    final standby = j != null && j['standby'] == true;
    final before = Backend.current;
    final target = await _switch(hint: standby ? j['active_url']?.toString() : null);
    final canRepeat = retry != null && (standby || safeToRepeat);
    if (target != null && target != before && canRepeat) {
      return _inner.send(_copy(retry, Backend.rebase(retry.url))!);
    }
    return http.StreamedResponse(Stream.value(bytes), resp.statusCode,
        headers: resp.headers, request: resp.request, reasonPhrase: resp.reasonPhrase);
  }
}
