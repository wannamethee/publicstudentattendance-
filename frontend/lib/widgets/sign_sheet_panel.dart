// บัญชีลงเวลาการร่วมกิจกรรม (in ตัวช่วย AI): pick the semester, write the three heading lines (or let the AI word the
// title), tick who is on the form (teachers / staff, class levels), and download an A4 PDF or Word file like the
// school's own sign-in sheet. The server builds it (sign_sheet.py) from the semester's lists; nothing is stored.
// The date line is worked out from the real calendar, the AI only words the title and sees nothing but the activity.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import '../models/semester_config.dart';
import '../services/api_service.dart';
import '../utils/app_theme.dart';

class SignSheetPanel extends StatefulWidget {
  final ApiService apiService;
  final bool aiConfigured;
  final int leftToday;
  final int dailyLimit;

  /// The AI was used: the page shows the new "left today" number.
  final ValueChanged<int> onAiUsed;
  const SignSheetPanel({
    super.key,
    required this.apiService,
    required this.aiConfigured,
    required this.leftToday,
    required this.dailyLimit,
    required this.onAiUsed,
  });

  @override
  State<SignSheetPanel> createState() => _SignSheetPanelState();
}

class _SignSheetPanelState extends State<SignSheetPanel> {
  List<SemesterConfigItem> _semesters = [];
  SemesterConfigItem? _sem;
  String? _loadError;
  bool _optionsLoading = false;
  List<Map<String, dynamic>> _staff = [];
  List<Map<String, dynamic>> _levels = [];
  final Set<int> _staffPicked = {};
  final Set<String> _levelsPicked = {};
  bool _withStaff = true;
  bool _withStudents = true;
  bool _showStaffList = false;
  String _cols = 'guardian';
  int _blank = 2;
  bool _landscape = false;

  final _activity = TextEditingController();
  final _place = TextEditingController();
  DateTime? _date;
  // the three heading lines: filled from the activity / place / date until the teacher types over one
  final List<TextEditingController> _lines = List.generate(3, (_) => TextEditingController());
  final List<bool> _typed = [false, false, false];
  Timer? _debounce;
  List<String> _aiTitles = [];
  String _aiNote = '';
  bool _aiBusy = false;
  String? _aiError;
  bool _downloading = false;

  ApiService get _api => widget.apiService;
  String get _year => _sem?.year ?? '';
  String get _term => _sem?.term ?? '';

  @override
  void initState() {
    super.initState();
    _loadSemesters();
  }

  @override
  void dispose() {
    _debounce?.cancel();
    _activity.dispose();
    _place.dispose();
    for (final c in _lines) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> _loadSemesters() async {
    try {
      final list = (await _api.getSemesterConfigs()).where((s) => s.isActive).toList();
      if (!mounted) return;
      final def = _api.defaultSemesterNotifier.value;
      setState(() {
        _semesters = list;
        _loadError = null;
        _sem = list.where((s) => def != null && s.term == def.term && s.year == def.year).firstOrNull ?? list.firstOrNull;
      });
      if (_sem != null) {
        _loadOptions();
        _refreshLines();
      }
    } catch (e) {
      if (mounted) setState(() => _loadError = e.toString().replaceFirst('Exception: ', ''));
    }
  }

  Future<void> _loadOptions() async {
    final sem = _sem;
    if (sem == null) return;
    setState(() => _optionsLoading = true);
    try {
      final d = await _api.getSignSheetOptions(sem.term, sem.year);
      if (!mounted || _sem != sem) return;
      setState(() {
        _staff = (d['staff'] as List? ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
        _levels = (d['levels'] as List? ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
        _staffPicked
          ..clear()
          ..addAll(_staff.map((s) => s['id'] as int));
        _levelsPicked
          ..clear()
          ..addAll(_levels.map((l) => '${l['class_level']}'));
        _loadError = null;
      });
    } catch (e) {
      if (mounted) _snack(e.toString().replaceFirst('Exception: ', ''), error: true);
    } finally {
      if (mounted) setState(() => _optionsLoading = false);
    }
  }

  String get _isoDate => _date == null
      ? ''
      : '${_date!.year.toString().padLeft(4, '0')}-${_date!.month.toString().padLeft(2, '0')}-${_date!.day.toString().padLeft(2, '0')}';

  /// Asks the server for the automatic wording and fills every line the teacher has not typed over.
  void _refreshLines() {
    _debounce?.cancel();
    _debounce = Timer(const Duration(milliseconds: 350), () async {
      try {
        final lines = await _api.getSignSheetHeading(
            year: _year, activity: _activity.text.trim(), place: _place.text.trim(), date: _isoDate);
        if (!mounted) return;
        setState(() {
          for (var i = 0; i < 3 && i < lines.length; i++) {
            if (!_typed[i]) _lines[i].text = lines[i];
          }
        });
      } catch (_) {}
    });
  }

  void _resetLines() {
    setState(() {
      for (var i = 0; i < 3; i++) {
        _typed[i] = false;
      }
    });
    _refreshLines();
  }

  Future<void> _pickDate() async {
    final now = DateTime.now();
    final d = await showDatePicker(
      context: context,
      initialDate: _date ?? now,
      firstDate: DateTime(now.year - 1),
      lastDate: DateTime(now.year + 3),
      helpText: 'วันที่จัดกิจกรรม',
    );
    if (d == null) return;
    setState(() => _date = d);
    _refreshLines();
  }

  Future<void> _askAi() async {
    final activity = _activity.text.trim();
    if (activity.isEmpty) {
      setState(() => _aiError = 'พิมพ์ชื่อหรือรายละเอียดของกิจกรรมก่อน เช่น ประชุมผู้ปกครอง หรือ ทัศนศึกษา');
      return;
    }
    setState(() {
      _aiBusy = true;
      _aiError = null;
      _aiTitles = [];
    });
    try {
      final d = await _api.suggestSignSheetTitles(activity: activity, year: _year, place: _place.text.trim());
      if (!mounted) return;
      setState(() {
        _aiTitles = (d['titles'] as List? ?? []).map((e) => '$e').toList();
        _aiNote = '${d['model_note'] ?? ''}';
      });
      widget.onAiUsed((d['left_today'] as num?)?.toInt() ?? widget.leftToday);
    } catch (e) {
      if (mounted) setState(() => _aiError = e.toString().replaceFirst('Exception: ', ''));
    } finally {
      if (mounted) setState(() => _aiBusy = false);
    }
  }

  void _useTitle(String t) {
    setState(() {
      _lines[0].text = t;
      _typed[0] = true;
    });
  }

  bool get _hasPeople => (_withStaff && _staffPicked.isNotEmpty) || (_withStudents && _levelsPicked.isNotEmpty);

  int get _pages {
    int p(int n) => n == 0 ? 0 : ((n - 1) ~/ (_landscape ? 15 : 25)) + 1;
    var total = _withStaff ? p(_staffPicked.length) : 0;
    if (_withStudents) {
      for (final l in _levels) {
        if (_levelsPicked.contains('${l['class_level']}')) total += p((l['count'] as num).toInt());
      }
    }
    return total;
  }

  int get _studentCount => _levels
      .where((l) => _levelsPicked.contains('${l['class_level']}'))
      .fold<int>(0, (a, l) => a + (l['count'] as num).toInt());

  Future<void> _download(String fmt, {bool inline = false}) async {
    if (!_hasPeople) {
      _snack('เลือกครู/บุคลากร หรือชั้นเรียนอย่างน้อย 1 รายการ', error: true);
      return;
    }
    setState(() => _downloading = true);
    try {
      final url = _api.signSheetFileUrl(
        term: _term,
        year: _year,
        fmt: fmt,
        lines: _lines.map((c) => c.text.trim()).toList(),
        activity: _activity.text.trim(),
        staff: !_withStaff || _staffPicked.isEmpty ? 'none' : (_staffPicked.length == _staff.length ? 'all' : (_staffPicked.toList()..sort()).join(',')),
        levels: !_withStudents || _levelsPicked.isEmpty ? 'none' : (_levelsPicked.length == _levels.length ? 'all' : _levelsPicked.join(',')),
        cols: _cols,
        blank: _blank,
        landscape: _landscape,
        inline: inline,
      );
      final uri = Uri.parse(url);
      if (!await launchUrl(uri, mode: LaunchMode.externalApplication)) {
        await launchUrl(uri, mode: LaunchMode.platformDefault);
      }
    } catch (e) {
      _snack('ดาวน์โหลดไม่สำเร็จ: ${e.toString().replaceFirst('Exception: ', '')}', error: true);
    } finally {
      if (mounted) setState(() => _downloading = false);
    }
  }

  void _snack(String msg, {bool error = false}) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(backgroundColor: error ? Colors.red.shade700 : null, content: Text(msg)));
  }

  // ---------------------------------------------------------------- UI

  @override
  Widget build(BuildContext context) {
    if (_loadError != null && _semesters.isEmpty) {
      return Padding(
        padding: const EdgeInsets.all(16),
        child: Column(children: [
          Text(_loadError!, style: TextStyle(color: Colors.red.shade700)),
          const SizedBox(height: 8),
          FilledButton(onPressed: _loadSemesters, child: const Text('ลองใหม่')),
        ]),
      );
    }
    if (_semesters.isEmpty) return const Padding(padding: EdgeInsets.all(24), child: Center(child: CircularProgressIndicator()));
    final canDownload = _api.currentUser?.canDownload ?? true;
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      _card(1, 'ภาคเรียนและปีการศึกษา (ใช้รายชื่อนักเรียนของภาคเรียนนี้)', _semesterPicker()),
      _card(2, 'หัวข้อบัญชี', _headingEditor()),
      _card(3, 'ใครอยู่ในบัญชี', _peoplePicker()),
      _card(4, 'ดาวน์โหลด', _downloadBar(canDownload)),
    ]);
  }

  Widget _card(int n, String title, Widget child) => Container(
        margin: const EdgeInsets.only(bottom: 12),
        padding: const EdgeInsets.all(14),
        decoration: BoxDecoration(color: Colors.white, borderRadius: BorderRadius.circular(14), border: Border.all(color: AppColors.borderSubtle)),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Row(children: [
            CircleAvatar(
                radius: 13,
                backgroundColor: AppColors.gold,
                child: Text('$n', style: const TextStyle(fontSize: 13, color: Colors.white, fontWeight: FontWeight.bold))),
            const SizedBox(width: 8),
            Expanded(child: Text(title, style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 15, color: AppColors.purpleDark))),
          ]),
          const SizedBox(height: 10),
          child,
        ]),
      );

  Widget _semesterPicker() => Wrap(spacing: 8, runSpacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
        for (final s in _semesters)
          ChoiceChip(
            label: Text(s.title.isNotEmpty ? s.title : 'ภาคเรียนที่ ${s.term}/${s.year}'),
            selected: _sem?.term == s.term && _sem?.year == s.year,
            onSelected: (_) {
              setState(() => _sem = s);
              _loadOptions();
              _refreshLines();
            },
          ),
        if (_optionsLoading) const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2)),
      ]);

  InputDecoration _dec(String label, {String? hint}) =>
      InputDecoration(labelText: label, hintText: hint, border: const OutlineInputBorder(), isDense: true);

  Widget _headingEditor() {
    final aiOff = !widget.aiConfigured || widget.leftToday <= 0 || _aiBusy;
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      Wrap(spacing: 10, runSpacing: 10, children: [
        SizedBox(
          width: 330,
          child: TextField(
            controller: _activity,
            decoration: _dec('ชื่อกิจกรรม', hint: 'เช่น ประชุมผู้ปกครอง, ทัศนศึกษา, วันไหว้ครู'),
            onChanged: (_) => _refreshLines(),
          ),
        ),
        SizedBox(
          width: 330,
          child: TextField(
            controller: _place,
            decoration: _dec('สถานที่ (ไม่บังคับ)', hint: 'เช่น ลานกิจกรรมใต้ถุนอาคาร 2'),
            onChanged: (_) => _refreshLines(),
          ),
        ),
        OutlinedButton.icon(
          onPressed: _pickDate,
          icon: const Icon(Icons.event_rounded, size: 18),
          label: Text(_date == null ? 'เลือกวันที่จัดกิจกรรม' : 'วันที่ ${_date!.day}/${_date!.month}/${_date!.year + 543}'),
        ),
        if (_date != null)
          TextButton(
            onPressed: () {
              setState(() => _date = null);
              _refreshLines();
            },
            child: const Text('ไม่ใส่วันที่'),
          ),
      ]),
      const SizedBox(height: 12),
      Row(children: [
        FilledButton.icon(
          style: FilledButton.styleFrom(backgroundColor: AppColors.purplePrimary),
          onPressed: aiOff ? null : _askAi,
          icon: _aiBusy
              ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
              : const Icon(Icons.auto_awesome_rounded, size: 18),
          label: Text(_aiBusy ? 'AI กำลังคิดหัวเรื่อง…' : 'ให้ AI ช่วยคิดหัวเรื่อง'),
        ),
        const SizedBox(width: 10),
        Flexible(
          child: Text(
            widget.aiConfigured ? 'เหลือวันนี้ ${widget.leftToday} / ${widget.dailyLimit} ครั้ง' : 'ผู้ดูแลระบบยังไม่ได้ใส่กุญแจ AI — พิมพ์หัวเรื่องเองได้ตามปกติ',
            style: TextStyle(color: Colors.grey.shade700, fontSize: 13),
          ),
        ),
      ]),
      const Padding(
        padding: EdgeInsets.only(top: 6),
        child: Text('AI เห็นแค่ชื่อกิจกรรม ปีการศึกษา และสถานที่ที่พิมพ์ ไม่เห็นรายชื่อครูหรือนักเรียน และไม่ได้เป็นคนคิดวันที่ (วันที่คำนวณจากปฏิทินจริง)',
            style: TextStyle(fontSize: 12, color: Colors.black54)),
      ),
      if (_aiError != null) _note(Icons.error_outline, Colors.red, _aiError!),
      if (_aiNote.isNotEmpty) _note(Icons.info_outline, Colors.orange, _aiNote),
      if (_aiTitles.isNotEmpty) ...[
        const SizedBox(height: 8),
        const Text('แตะเพื่อใช้เป็นบรรทัดที่ 1', style: TextStyle(fontSize: 12, color: Colors.black54)),
        const SizedBox(height: 4),
        Wrap(spacing: 8, runSpacing: 8, children: [
          for (final t in _aiTitles) ActionChip(label: Text(t), onPressed: () => _useTitle(t)),
        ]),
      ],
      const Divider(height: 24),
      Row(children: [
        const Expanded(child: Text('หัวเรื่องที่จะพิมพ์ (แก้ไขได้ทุกบรรทัด)', style: TextStyle(fontWeight: FontWeight.w600))),
        if (_typed.any((e) => e)) TextButton(onPressed: _resetLines, child: const Text('ใช้ค่าอัตโนมัติทั้งหมด')),
      ]),
      const SizedBox(height: 6),
      for (var i = 0; i < 3; i++)
        Padding(
          padding: const EdgeInsets.only(bottom: 8),
          child: TextField(
            controller: _lines[i],
            textAlign: TextAlign.center,
            style: const TextStyle(fontWeight: FontWeight.bold),
            decoration: _dec(const ['บรรทัดที่ 1 หัวเรื่อง', 'บรรทัดที่ 2 สถานที่', 'บรรทัดที่ 3 วันที่'][i]),
            onChanged: (_) => _typed[i] = true,
          ),
        ),
    ]);
  }

  Widget _note(IconData icon, MaterialColor c, String text) => Container(
        margin: const EdgeInsets.only(top: 8),
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
        decoration: BoxDecoration(color: c.shade50, borderRadius: BorderRadius.circular(10), border: Border.all(color: c.shade200)),
        child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Icon(icon, size: 18, color: c.shade700),
          const SizedBox(width: 8),
          Expanded(child: Text(text, style: TextStyle(fontSize: 13, color: c.shade900))),
        ]),
      );

  Widget _peoplePicker() {
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      SwitchListTile(
        contentPadding: EdgeInsets.zero,
        title: const Text('ข้าราชการครูและบุคลากรทางการศึกษา', style: TextStyle(fontWeight: FontWeight.w600)),
        subtitle: Text('ที่ / ชื่อ-สกุล / ลายมือชื่อ / เวลามา / ลายมือชื่อ / เวลากลับ  •  ${_staffPicked.length} จาก ${_staff.length} คน'),
        value: _withStaff,
        onChanged: (v) => setState(() => _withStaff = v),
      ),
      if (_withStaff) ...[
        Align(
          alignment: Alignment.centerLeft,
          child: TextButton.icon(
            onPressed: () => setState(() => _showStaffList = !_showStaffList),
            icon: Icon(_showStaffList ? Icons.expand_less : Icons.expand_more),
            label: Text(_showStaffList ? 'ซ่อนรายชื่อ' : 'เลือกรายชื่อ (ติ๊กออกได้ เช่น คนที่ไม่ต้องลงชื่อ)'),
          ),
        ),
        if (_showStaffList)
          Wrap(spacing: 8, runSpacing: 4, children: [
            for (final s in _staff)
              FilterChip(
                label: Text('${s['name']}'),
                selected: _staffPicked.contains(s['id']),
                onSelected: (v) => setState(() => v ? _staffPicked.add(s['id'] as int) : _staffPicked.remove(s['id'])),
              ),
          ]),
      ],
      const Divider(height: 20),
      SwitchListTile(
        contentPadding: EdgeInsets.zero,
        title: const Text('นักเรียน แยกหน้าละหนึ่งชั้น', style: TextStyle(fontWeight: FontWeight.w600)),
        subtitle: Text(_levels.isEmpty ? 'ภาคเรียนนี้ยังไม่มีรายชื่อนักเรียน' : 'นักเรียนทั้งหมดที่เลือก $_studentCount คน'),
        value: _withStudents,
        onChanged: (v) => setState(() => _withStudents = v),
      ),
      if (_withStudents && _levels.isNotEmpty) ...[
        Wrap(spacing: 8, runSpacing: 4, children: [
          for (final l in _levels)
            FilterChip(
              label: Text('${l['class_level']}  (${l['count']} คน)'),
              selected: _levelsPicked.contains('${l['class_level']}'),
              onSelected: (v) => setState(() => v ? _levelsPicked.add('${l['class_level']}') : _levelsPicked.remove('${l['class_level']}')),
            ),
        ]),
        const SizedBox(height: 10),
        const Text('ตารางของนักเรียน', style: TextStyle(fontWeight: FontWeight.w600)),
        const SizedBox(height: 4),
        Wrap(spacing: 8, runSpacing: 8, children: [
          ChoiceChip(
            label: const Text('ผู้ปกครอง: ชื่อผู้ปกครอง + เบอร์โทรศัพท์ (เขียนเอง)'),
            selected: _cols == 'guardian',
            onSelected: (_) => setState(() => _cols = 'guardian'),
          ),
          ChoiceChip(
            label: const Text('ลงชื่อ: ลายมือชื่อ + เวลามา / เวลากลับ'),
            selected: _cols == 'sign',
            onSelected: (_) => setState(() => _cols = 'sign'),
          ),
        ]),
      ],
      const Divider(height: 20),
      Wrap(spacing: 16, runSpacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
        Row(mainAxisSize: MainAxisSize.min, children: [
          const Text('แถวว่างท้ายตาราง '),
          DropdownButton<int>(
            value: _blank,
            items: [for (var i = 0; i <= 10; i++) DropdownMenuItem(value: i, child: Text('$i'))],
            onChanged: (v) => setState(() => _blank = v ?? 2),
          ),
          const Text(' แถว (สำหรับคนที่ไม่มีชื่อ)'),
        ]),
        ChoiceChip(label: const Text('กระดาษ A4 แนวตั้ง'), selected: !_landscape, onSelected: (_) => setState(() => _landscape = false)),
        ChoiceChip(label: const Text('A4 แนวนอน'), selected: _landscape, onSelected: (_) => setState(() => _landscape = true)),
      ]),
    ]);
  }

  Widget _downloadBar(bool canDownload) {
    final off = !canDownload || _downloading || !_hasPeople;
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      Text(_hasPeople ? 'ประมาณ $_pages หน้า  •  ตารางอยู่กลางหน้า A4 หัวเรื่องซ้ำทุกหน้า' : 'ยังไม่ได้เลือกรายชื่อ',
          style: TextStyle(color: Colors.grey.shade700)),
      const SizedBox(height: 8),
      Wrap(spacing: 10, runSpacing: 10, children: [
        FilledButton.icon(
          style: FilledButton.styleFrom(backgroundColor: AppColors.purplePrimary, padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 14)),
          onPressed: off ? null : () => _download('pdf'),
          icon: _downloading
              ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
              : const Icon(Icons.picture_as_pdf_rounded),
          label: const Text('ดาวน์โหลด PDF'),
        ),
        OutlinedButton.icon(
          style: OutlinedButton.styleFrom(padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 14)),
          onPressed: off ? null : () => _download('docx'),
          icon: const Icon(Icons.description_rounded),
          label: const Text('ดาวน์โหลด Word (แก้ไขต่อได้)'),
        ),
        OutlinedButton.icon(
          style: OutlinedButton.styleFrom(padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 14)),
          onPressed: off ? null : () => _download('pdf', inline: true),
          icon: const Icon(Icons.visibility_rounded),
          label: const Text('ดูตัวอย่าง'),
        ),
      ]),
      if (!canDownload)
        const Padding(
          padding: EdgeInsets.only(top: 8),
          child: Text('บัญชีผู้ใช้นี้ดูบนหน้าจอได้อย่างเดียว ดาวน์โหลดไฟล์ไม่ได้', style: TextStyle(color: Colors.black54, fontSize: 13)),
        ),
    ]);
  }
}
