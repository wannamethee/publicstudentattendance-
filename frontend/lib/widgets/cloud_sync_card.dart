import 'dart:async';

import 'package:flutter/material.dart';

import '../services/api_service.dart';
import '../services/backend.dart';

/// ข้อมูลที่เครื่องโรงเรียนกับเซิร์ฟเวอร์คลาวด์แก้ต่างกัน (ตารางของผู้ดูแลระบบ) รอให้ผู้ดูแลระบบเลือก
/// เปิดได้จากแถบแจ้งเตือนด้านบน และจากการ์ดในหน้าตั้งค่า
/// The app's Navigator (MaterialApp.navigatorKey): the banner sits above it and needs it to open dialogs.
final GlobalKey<NavigatorState> appNavigatorKey = GlobalKey<NavigatorState>();

Future<void> showSyncConflictsDialog(BuildContext context, ApiService api) {
  final ctx = appNavigatorKey.currentContext ?? context;
  return showDialog<void>(context: ctx, builder: (_) => _ConflictsDialog(api: api));
}

const _tableNames = {
  'app_settings': 'การตั้งค่าระบบ',
  'class_advisors': 'ครูที่ปรึกษา',
  'class_students': 'รายชื่อนักเรียนในห้อง',
  'course_catalog': 'คลังรายวิชา',
  'courses': 'รายวิชา',
  'daily_attendance_config': 'ปฏิทินเช็คเวลาเรียนรวม',
  'exam_course_times': 'เวลาสอบรายวิชา',
  'exam_timetables': 'ตารางสอบ',
  'exam_windows': 'ช่วงสอบ',
  'school_signatories': 'ผู้ลงนาม',
  'school_teachers': 'รายชื่อครู',
  'semester_configs': 'ภาคเรียน',
  'student_dmc_info': 'ข้อมูลนักเรียน (DMC)',
  'students': 'นักเรียน',
  'system_admins': 'ผู้ดูแลระบบ',
  'teacher_timetables': 'ตารางสอนครู',
};

class _ConflictsDialog extends StatefulWidget {
  final ApiService api;
  const _ConflictsDialog({required this.api});

  @override
  State<_ConflictsDialog> createState() => _ConflictsDialogState();
}

class _ConflictsDialogState extends State<_ConflictsDialog> {
  List<Map<String, dynamic>> _items = [];
  final Map<String, String> _choice = {};
  bool _loading = true;
  bool _busy = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final d = await widget.api.syncConflicts();
      if (!mounted) return;
      setState(() {
        _items = (d['items'] as List? ?? const []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
        final chosen = Map<String, dynamic>.from(d['choices'] as Map? ?? const {});
        chosen.forEach((k, v) => _choice[k] = '$v');
        _loading = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e.toString().replaceFirst('Exception: ', '');
        _loading = false;
      });
    }
  }

  Future<void> _save({String? everything}) async {
    setState(() => _busy = true);
    try {
      await widget.api.syncResolve(Map<String, String>.from(_choice), everything: everything);
      if (!mounted) return;
      Navigator.of(context).pop();
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text('บันทึกการเลือกแล้ว เมื่อเลือกครบทุกรายการ เครื่องโรงเรียนจะรวมข้อมูลและรับงานคืนภายในประมาณ 1 นาที')));
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = e.toString().replaceFirst('Exception: ', '');
      });
    }
  }

  String _show(dynamic v) => v == null ? '(ไม่มี / ถูกลบ)' : '$v';

  Widget _diff(Map<String, dynamic> item) {
    final local = item['local'] == null ? null : Map<String, dynamic>.from(item['local'] as Map);
    final cloud = item['cloud'] == null ? null : Map<String, dynamic>.from(item['cloud'] as Map);
    final keys = <String>{...?local?.keys, ...?cloud?.keys};
    final rows = <TableRow>[
      const TableRow(children: [
        Padding(padding: EdgeInsets.all(4), child: Text('ช่อง', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 12))),
        Padding(padding: EdgeInsets.all(4), child: Text('เครื่องโรงเรียน', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 12))),
        Padding(padding: EdgeInsets.all(4), child: Text('คลาวด์', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 12))),
      ]),
    ];
    for (final k in keys) {
      final a = local?[k];
      final b = cloud?[k];
      if (local != null && cloud != null && '$a' == '$b') continue; // show only what differs
      rows.add(TableRow(children: [
        Padding(padding: const EdgeInsets.all(4), child: Text(k, style: const TextStyle(fontSize: 12))),
        Padding(padding: const EdgeInsets.all(4), child: Text(_show(a), style: const TextStyle(fontSize: 12))),
        Padding(padding: const EdgeInsets.all(4), child: Text(_show(b), style: const TextStyle(fontSize: 12))),
      ]));
    }
    return Table(columnWidths: const {0: FlexColumnWidth(1.2), 1: FlexColumnWidth(2), 2: FlexColumnWidth(2)}, children: rows);
  }

  @override
  Widget build(BuildContext context) {
    final open = _items.where((i) => !_choice.containsKey(i['id'])).length;
    return AlertDialog(
      title: const Text('ข้อมูลที่ขัดกัน รอผู้ดูแลระบบเลือก'),
      content: SizedBox(
        width: 760,
        child: _loading
            ? const SizedBox(height: 80, child: Center(child: CircularProgressIndicator()))
            : _items.isEmpty
                ? Text(_error ?? 'ไม่มีข้อมูลที่ขัดกัน')
                : SingleChildScrollView(
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      const Text(
                          'ระหว่างที่เครื่องโรงเรียนไม่พร้อม มีการแก้ข้อมูลเดียวกันทั้งสองฝั่ง แต่ละรายการเลือกว่าจะใช้ข้อมูลฝั่งไหน '
                          'ข้อมูลที่ไม่ถูกเลือกจะถูกเก็บสำรองไว้ในไฟล์ ส่วนข้อมูลที่ครูกรอกเอง (คะแนน เวลาเรียน ใบลา) ระบบเลือกฉบับใหม่กว่าให้แล้ว',
                          style: TextStyle(fontSize: 13)),
                      if (_error != null) Padding(padding: const EdgeInsets.only(top: 8), child: Text(_error!, style: const TextStyle(color: Colors.red))),
                      const SizedBox(height: 8),
                      for (final it in _items)
                        Card(
                          margin: const EdgeInsets.symmetric(vertical: 6),
                          child: Padding(
                            padding: const EdgeInsets.all(10),
                            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                              Text(_tableNames['${it['table']}'] ?? '${it['table']}', style: const TextStyle(fontWeight: FontWeight.bold)),
                              const SizedBox(height: 4),
                              _diff(it),
                              RadioGroup<String>(
                                groupValue: _choice['${it['id']}'],
                                onChanged: (v) => setState(() => _choice['${it['id']}'] = v ?? ''),
                                child: Row(children: const [
                                  Expanded(child: RadioListTile<String>(dense: true, value: 'local', title: Text('ใช้ของเครื่องโรงเรียน'))),
                                  Expanded(child: RadioListTile<String>(dense: true, value: 'cloud', title: Text('ใช้ของคลาวด์'))),
                                ]),
                              ),
                            ]),
                          ),
                        ),
                    ]),
                  ),
      ),
      actions: [
        TextButton(onPressed: _busy ? null : () => Navigator.of(context).pop(), child: const Text('ปิด')),
        if (_items.isNotEmpty) ...[
          TextButton(onPressed: _busy ? null : () => _save(everything: 'local'), child: const Text('ใช้ของเครื่องโรงเรียนทั้งหมด')),
          TextButton(onPressed: _busy ? null : () => _save(everything: 'cloud'), child: const Text('ใช้ของคลาวด์ทั้งหมด')),
          FilledButton(
              onPressed: _busy || _choice.isEmpty ? null : () => _save(), child: Text(open > 0 ? 'บันทึก (ยังเหลือ $open รายการ)' : 'บันทึกการเลือก')),
        ],
      ],
    );
  }
}

/// การ์ดในหน้าตั้งค่า (ผู้ดูแลระบบ): สถานะการสำรองข้อมูลขึ้นคลาวด์ และปุ่มเปิดรายการที่ขัดกัน
class CloudSyncCard extends StatefulWidget {
  final ApiService apiService;
  const CloudSyncCard({super.key, required this.apiService});

  @override
  State<CloudSyncCard> createState() => _CloudSyncCardState();
}

class _CloudSyncCardState extends State<CloudSyncCard> {
  Map<String, dynamic>? _st;
  String? _error;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final d = await widget.apiService.syncStatus();
      if (!mounted) return;
      setState(() {
        _st = d;
        _error = null;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() => _error = e.toString().replaceFirst('Exception: ', ''));
    }
  }

  Future<void> _pushNow() async {
    setState(() => _busy = true);
    try {
      await widget.apiService.syncPushNow();
      await _load();
    } catch (e) {
      if (mounted) setState(() => _error = e.toString().replaceFirst('Exception: ', ''));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  String _ago(dynamic ts) {
    if (ts == null) return 'ยังไม่เคย';
    final s = DateTime.now().millisecondsSinceEpoch / 1000 - (ts as num).toDouble();
    if (s < 90) return 'เมื่อสักครู่';
    if (s < 5400) return '${(s / 60).round()} นาทีที่แล้ว';
    return '${(s / 3600).round()} ชั่วโมงที่แล้ว';
  }

  @override
  Widget build(BuildContext context) {
    final sync = Map<String, dynamic>.from((_st?['sync'] as Map?) ?? const {});
    final fo = Map<String, dynamic>.from((_st?['failover'] as Map?) ?? const {});
    final enabled = sync['enabled'] == true;
    final active = '${fo['active'] ?? ''}';
    final open = (sync['conflicts_open'] ?? 0) as int;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            const Icon(Icons.cloud_sync_rounded),
            const SizedBox(width: 8),
            Text('สำรองข้อมูลขึ้นคลาวด์ และสลับเครื่องอัตโนมัติ', style: Theme.of(context).textTheme.titleMedium),
            const Spacer(),
            IconButton(onPressed: _load, icon: const Icon(Icons.refresh_rounded), tooltip: 'โหลดใหม่'),
          ]),
          if (_error != null) Text(_error!, style: const TextStyle(color: Colors.red)),
          if (_st == null && _error == null) const LinearProgressIndicator(),
          if (_st != null && fo['failover'] != true && !enabled)
            const Text('ยังไม่ได้เปิดใช้ (ตั้งค่าที่ไฟล์ cloud.env บนเครื่องโรงเรียน)'),
          if (_st != null && (fo['failover'] == true || enabled)) ...[
            Text('เครื่องที่ทำงานอยู่ตอนนี้: ${active == 'school' ? 'เครื่องโรงเรียน' : active == 'cloud' ? 'เซิร์ฟเวอร์คลาวด์' : 'กำลังสลับเครื่อง'}'),
            if (enabled) Text('ส่งข้อมูลขึ้นคลาวด์ล่าสุด: ${_ago(sync['last_push'])}'),
            if (enabled && '${sync['last_error'] ?? ''}'.isNotEmpty)
              Text('ส่งไม่สำเร็จ: ${sync['last_error']}', style: const TextStyle(color: Colors.red)),
            const SizedBox(height: 8),
            Row(children: [
              if (enabled) OutlinedButton.icon(onPressed: _busy ? null : _pushNow, icon: const Icon(Icons.cloud_upload_rounded), label: const Text('ส่งขึ้นคลาวด์เดี๋ยวนี้')),
              if (open > 0) ...[
                const SizedBox(width: 8),
                FilledButton.icon(
                    onPressed: () async {
                      await showSyncConflictsDialog(context, widget.apiService);
                      _load();
                    },
                    icon: const Icon(Icons.warning_amber_rounded),
                    label: Text('มีข้อมูลที่ขัดกัน $open รายการ — เลือก')),
              ],
            ]),
          ],
        ]),
      ),
    );
  }
}

/// แถบบนสุดของทุกหน้า: กำลังย้ายไปเครื่องอื่น / ใช้เซิร์ฟเวอร์สำรองบนคลาวด์ / (ผู้ดูแลระบบ) มีข้อมูลที่ขัดกันรอเลือก
class ServerBanner extends StatefulWidget {
  final ApiService apiService;
  final Widget child;
  const ServerBanner({super.key, required this.apiService, required this.child});

  @override
  State<ServerBanner> createState() => _ServerBannerState();
}

class _ServerBannerState extends State<ServerBanner> {
  Timer? _timer;
  bool _onSpare = false;
  int _open = 0;

  @override
  void initState() {
    super.initState();
    _poll();
    _timer = Timer.periodic(const Duration(seconds: 15), (_) => _poll());
    // the first look comes before the login has finished: look again shortly (the admin's banner needs the session)
    Timer(const Duration(seconds: 4), _poll);
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  Future<void> _poll() async {
    try {
      final st = await widget.apiService.serverStatus();
      final onSpare = st['failover'] == true && '${st['primary']}' == 'school' && '${st['active']}' == 'cloud';
      var open = 0;
      if (widget.apiService.isAdmin && st['failover'] == true) {
        try {
          final d = await widget.apiService.syncStatus();
          open = ((d['sync'] as Map?)?['conflicts_open'] ?? 0) as int;
        } catch (_) {}
      }
      if (mounted && (onSpare != _onSpare || open != _open)) setState(() {
        _onSpare = onSpare;
        _open = open;
      });
    } catch (_) {}
  }

  Widget _strip(BuildContext context, Color color, IconData icon, String text, {Widget? action}) {
    return Material(
      color: color,
      child: SafeArea(
        bottom: false,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
          child: Row(children: [
            Icon(icon, size: 18),
            const SizedBox(width: 8),
            Expanded(child: Text(text, style: const TextStyle(fontSize: 13))),
            if (action != null) action,
          ]),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Column(children: [
      ValueListenableBuilder<String?>(
        valueListenable: Backend.switching,
        builder: (context, msg, _) =>
            msg == null ? const SizedBox.shrink() : _strip(context, const Color(0xFFE0F2FE), Icons.sync_rounded, msg),
      ),
      if (_onSpare)
        _strip(context, const Color(0xFFFEF3C7), Icons.cloud_rounded,
            'ขณะนี้ใช้เซิร์ฟเวอร์สำรองบนคลาวด์ (เครื่องโรงเรียนยังไม่พร้อม) อาจช้ากว่าปกติ ข้อมูลที่บันทึกจะถูกรวมกลับเมื่อเครื่องโรงเรียนพร้อม'),
      if (_open > 0)
        _strip(context, const Color(0xFFFED7AA), Icons.warning_amber_rounded, 'มีข้อมูลที่ขัดกัน $_open รายการ รอผู้ดูแลระบบเลือก เครื่องโรงเรียนจึงยังไม่รับงานคืน',
            action: TextButton(onPressed: () => showSyncConflictsDialog(context, widget.apiService).then((_) => _poll()), child: const Text('เลือก'))),
      Expanded(child: widget.child),
    ]);
  }
}
