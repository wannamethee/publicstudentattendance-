// ใบข้อสอบกระดาษ (in ตัวช่วย AI, under the questions the teacher kept): the header lines and the คำสั่ง come from the course
// and the questions (editable), the layout follows the school's sample papers (one or two columns, with or without the
// dividing line, page frame, emblem, name / room / number line), and the server (exam_paper.py) builds the PDF or Word file
// plus an answer key for the teacher. Nothing is saved: the questions go to the server once, as a 20-minute ticket.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';

import '../services/api_service.dart';
import '../utils/app_theme.dart';

class ExamPaperPanel extends StatefulWidget {
  final ApiService apiService;
  final Map<String, dynamic> course;
  final String term;
  final String year;

  /// quiz / midterm / final
  final String target;

  /// the questions the teacher kept (same shape as the review cards)
  final List<Map<String, dynamic>> questions;

  /// their raw points added up (per statement / pair / blank for the sets)
  final double totalPoints;

  /// before the AI has drafted anything: how many questions of which kinds the teacher asked for, so the header
  /// (จำนวนข้อ, คะแนนเต็ม, คำสั่ง) can already be seen and edited
  final int plannedCount;
  final List<String> plannedKinds;
  const ExamPaperPanel({
    super.key,
    required this.apiService,
    required this.course,
    required this.term,
    required this.year,
    required this.target,
    required this.questions,
    required this.totalPoints,
    this.plannedCount = 0,
    this.plannedKinds = const [],
  });

  @override
  State<ExamPaperPanel> createState() => _ExamPaperPanelState();
}

class _ExamPaperPanelState extends State<ExamPaperPanel> {
  static const _lineLabels = ['บรรทัดที่ 1 หัวเรื่อง', 'บรรทัดที่ 2 รายวิชา', 'บรรทัดที่ 3 ชั้น / โรงเรียน', 'บรรทัดที่ 4 จำนวนข้อ คะแนน เวลา'];
  final List<TextEditingController> _lines = List.generate(4, (_) => TextEditingController());
  final List<bool> _typed = List.filled(4, false);
  final _instruction = TextEditingController();
  bool _instructionTyped = false;
  late final TextEditingController _minutes;
  Timer? _debounce;
  bool _hasLogo = false;
  bool _busy = false;

  int _columns = 2;
  bool _divider = true;
  bool _frame = true;
  bool _logo = true;
  bool _nameLine = true;
  bool _sections = true;
  bool _summary = true;
  bool _keyExplain = false;
  int _fontSize = 16;
  String _digits = 'thai';

  ApiService get _api => widget.apiService;

  List<String> get _kinds {
    const order = ['choice', 'truefalse', 'match', 'number', 'text', 'cloze', 'photo'];
    final have = widget.questions.isNotEmpty ? widget.questions.map((q) => '${q['type']}').toSet() : widget.plannedKinds.toSet();
    return [for (final k in order) if (have.contains(k)) k];
  }

  int get _count => widget.questions.isNotEmpty ? widget.questions.length : widget.plannedCount;
  double get _points => widget.questions.isNotEmpty ? widget.totalPoints : widget.plannedCount.toDouble();

  @override
  void initState() {
    super.initState();
    _minutes = TextEditingController(text: widget.target == 'quiz' ? '30' : (widget.target == 'midterm' ? '60' : '90'));
    _refresh();
  }

  @override
  void didUpdateWidget(ExamPaperPanel old) {
    super.didUpdateWidget(old);
    if (old.questions.length != widget.questions.length ||
        old.totalPoints != widget.totalPoints ||
        old.plannedCount != widget.plannedCount ||
        old.plannedKinds.join(',') != widget.plannedKinds.join(',') ||
        old.target != widget.target ||
        old.course['course_code'] != widget.course['course_code'] ||
        old.questions.map((q) => q['type']).join(',') != widget.questions.map((q) => q['type']).join(',')) {
      _refresh();
    }
  }

  @override
  void dispose() {
    _debounce?.cancel();
    _instruction.dispose();
    _minutes.dispose();
    for (final c in _lines) {
      c.dispose();
    }
    super.dispose();
  }

  int get _minutesValue => int.tryParse(_minutes.text.trim()) ?? 0;

  /// Asks the server for the automatic wording and fills what the teacher has not typed over.
  void _refresh() {
    _debounce?.cancel();
    _debounce = Timer(const Duration(milliseconds: 350), () async {
      try {
        final d = await _api.getExamPaperHeading(
          courseCode: '${widget.course['course_code']}',
          term: widget.term,
          year: widget.year,
          target: widget.target,
          count: _count,
          points: _points,
          minutes: _minutesValue,
          kinds: _kinds.join(','),
          digits: _digits,
        );
        if (!mounted) return;
        final lines = (d['lines'] as List? ?? []).map((e) => '$e').toList();
        setState(() {
          for (var i = 0; i < 4 && i < lines.length; i++) {
            if (!_typed[i]) _lines[i].text = lines[i];
          }
          if (!_instructionTyped) _instruction.text = '${d['instruction'] ?? ''}';
          _hasLogo = d['has_logo'] == true;
          if (!_hasLogo) _logo = false;
        });
      } catch (_) {}
    });
  }

  void _resetAuto() {
    setState(() {
      for (var i = 0; i < 4; i++) {
        _typed[i] = false;
      }
      _instructionTyped = false;
    });
    _refresh();
  }

  Future<void> _download(String fmt, {String part = 'paper', bool inline = false}) async {
    if (widget.questions.isEmpty) {
      _snack('เลือกข้อสอบอย่างน้อย 1 ข้อก่อน', error: true);
      return;
    }
    setState(() => _busy = true);
    try {
      final ticket = await _api.prepareExamPaper({
        'course_code': widget.course['course_code'],
        'term': widget.term,
        'year': widget.year,
        'target': widget.target,
        'questions': widget.questions,
        'lines': _lines.map((c) => c.text.trim()).toList(),
        'instruction': _instruction.text.trim(),
        'name_line': _nameLine,
        'logo': _logo && _hasLogo,
        'columns': _columns,
        'divider': _divider,
        'frame': _frame,
        'font_size': _fontSize,
        'digits': _digits,
        'sections': _sections,
        'summary': _summary,
        'key_explain': _keyExplain,
      });
      final uri = Uri.parse(_api.examPaperFileUrl(ticket, fmt, part: part, inline: inline));
      if (!await launchUrl(uri, mode: LaunchMode.externalApplication)) {
        await launchUrl(uri, mode: LaunchMode.platformDefault);
      }
    } catch (e) {
      _snack('ทำไฟล์ไม่สำเร็จ: ${e.toString().replaceFirst('Exception: ', '')}', error: true);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  void _snack(String msg, {bool error = false}) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(backgroundColor: error ? Colors.red.shade700 : null, content: Text(msg)));
  }

  InputDecoration _dec(String label) => InputDecoration(labelText: label, border: const OutlineInputBorder(), isDense: true);

  @override
  Widget build(BuildContext context) {
    final canDownload = _api.currentUser?.canDownload ?? true;
    final off = !canDownload || _busy || widget.questions.isEmpty;
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      if (widget.questions.isEmpty)
        Container(
          margin: const EdgeInsets.only(bottom: 10),
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
          decoration: BoxDecoration(color: Colors.blue.shade50, borderRadius: BorderRadius.circular(10), border: Border.all(color: Colors.blue.shade200)),
          child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Icon(Icons.info_outline, size: 18, color: Colors.blue.shade700),
            const SizedBox(width: 8),
            Expanded(
                child: Text(
                    'หัวกระดาษด้านล่างเตรียมไว้ให้แล้วตามรายวิชาและจำนวนข้อที่ตั้งไว้ แก้ไขได้เลย • ปุ่มดาวน์โหลด Word / PDF จะใช้ได้เมื่อ AI ร่างข้อสอบเสร็จและมีข้อที่เลือกไว้อย่างน้อย 1 ข้อ',
                    style: TextStyle(fontSize: 13, color: Colors.blue.shade900))),
          ]),
        ),
      Text(widget.questions.isEmpty
              ? 'ตั้งไว้ $_count ข้อ  •  จัดหน้า A4 ตามตัวอย่างข้อสอบของโรงเรียน'
              : 'ใช้ข้อที่เลือก ${widget.questions.length} ข้อ  •  รวม ${_pts(widget.totalPoints)} คะแนนดิบ  •  จัดหน้า A4 ตามตัวอย่างข้อสอบของโรงเรียน',
          style: TextStyle(color: Colors.grey.shade700)),
      const SizedBox(height: 10),
      Row(children: [
        const Expanded(child: Text('หัวกระดาษที่จะพิมพ์ (แก้ไขได้ทุกบรรทัด)', style: TextStyle(fontWeight: FontWeight.w600))),
        if (_typed.any((e) => e) || _instructionTyped) TextButton(onPressed: _resetAuto, child: const Text('ใช้ค่าอัตโนมัติทั้งหมด')),
      ]),
      const SizedBox(height: 6),
      for (var i = 0; i < 4; i++)
        Padding(
          padding: const EdgeInsets.only(bottom: 8),
          child: TextField(
            controller: _lines[i],
            textAlign: TextAlign.center,
            style: TextStyle(fontWeight: FontWeight.bold, fontSize: i == 0 ? 16 : 14),
            decoration: _dec(_lineLabels[i]),
            onChanged: (_) => _typed[i] = true,
          ),
        ),
      TextField(
        controller: _instruction,
        minLines: 1,
        maxLines: 3,
        decoration: _dec('คำสั่ง (ข้อความหลังคำว่า "คำสั่ง:")'),
        onChanged: (_) => _instructionTyped = true,
      ),
      const Divider(height: 24),
      const Text('การจัดหน้า', style: TextStyle(fontWeight: FontWeight.w600)),
      const SizedBox(height: 6),
      Wrap(spacing: 8, runSpacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
        ChoiceChip(label: const Text('แบ่งสองคอลัมน์'), selected: _columns == 2, onSelected: (_) => setState(() => _columns = 2)),
        ChoiceChip(label: const Text('คอลัมน์เดียว (เต็มหน้า)'), selected: _columns == 1, onSelected: (_) => setState(() => _columns = 1)),
        FilterChip(
            label: const Text('เส้นขีดแบ่งคอลัมน์'),
            selected: _divider && _columns == 2,
            onSelected: _columns == 2 ? (v) => setState(() => _divider = v) : null),
        FilterChip(label: const Text('กรอบรอบหน้ากระดาษ'), selected: _frame, onSelected: (v) => setState(() => _frame = v)),
        if (_hasLogo) FilterChip(label: const Text('ตราโรงเรียน'), selected: _logo, onSelected: (v) => setState(() => _logo = v)),
        FilterChip(label: const Text('ช่องชื่อ-นามสกุล ห้อง เลขที่'), selected: _nameLine, onSelected: (v) => setState(() => _nameLine = v)),
        if (_kinds.length > 1) FilterChip(label: const Text('แบ่งเป็นตอนที่ ๑ ๒ ๓'), selected: _sections, onSelected: (v) => setState(() => _sections = v)),
        if (_kinds.length > 1 && _sections)
          FilterChip(label: const Text('ตารางสรุปตอนและคะแนน'), selected: _summary, onSelected: (v) => setState(() => _summary = v)),
      ]),
      const SizedBox(height: 12),
      Wrap(spacing: 16, runSpacing: 10, crossAxisAlignment: WrapCrossAlignment.center, children: [
        SizedBox(
          width: 150,
          child: TextField(
            controller: _minutes,
            keyboardType: TextInputType.number,
            decoration: _dec('เวลาสอบ (นาที)'),
            onChanged: (_) => _refresh(),
          ),
        ),
        Row(mainAxisSize: MainAxisSize.min, children: [
          const Text('ขนาดตัวอักษร '),
          DropdownButton<int>(
            value: _fontSize,
            items: [for (final s in const [14, 15, 16, 17, 18]) DropdownMenuItem(value: s, child: Text('$s'))],
            onChanged: (v) => setState(() => _fontSize = v ?? 16),
          ),
        ]),
        Row(mainAxisSize: MainAxisSize.min, children: [
          const Text('เลขข้อ / จำนวน '),
          DropdownButton<String>(
            value: _digits,
            items: const [DropdownMenuItem(value: 'thai', child: Text('เลขไทย ๑ ๒ ๓')), DropdownMenuItem(value: 'arabic', child: Text('เลขอารบิก 1 2 3'))],
            onChanged: (v) {
              setState(() => _digits = v ?? 'thai');
              _refresh();
            },
          ),
        ]),
      ]),
      const Divider(height: 24),
      Wrap(spacing: 10, runSpacing: 10, children: [
        FilledButton.icon(
          style: FilledButton.styleFrom(backgroundColor: AppColors.purplePrimary, padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 14)),
          onPressed: off ? null : () => _download('pdf'),
          icon: _busy
              ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
              : const Icon(Icons.picture_as_pdf_rounded),
          label: const Text('ดาวน์โหลดใบข้อสอบ PDF'),
        ),
        OutlinedButton.icon(
          style: OutlinedButton.styleFrom(padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 14)),
          onPressed: off ? null : () => _download('docx'),
          icon: const Icon(Icons.description_rounded),
          label: const Text('ใบข้อสอบ Word (แก้ไขต่อได้)'),
        ),
        OutlinedButton.icon(
          style: OutlinedButton.styleFrom(padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 14)),
          onPressed: off ? null : () => _download('pdf', inline: true),
          icon: const Icon(Icons.visibility_rounded),
          label: const Text('ดูตัวอย่าง'),
        ),
      ]),
      const SizedBox(height: 14),
      const Text('เฉลยสำหรับครู (แยกไฟล์ ไม่ปนกับใบข้อสอบ)', style: TextStyle(fontWeight: FontWeight.w600)),
      SwitchListTile(
        contentPadding: EdgeInsets.zero,
        dense: true,
        title: const Text('ใส่วิธีทำ / เหตุผลที่ AI เขียนไว้ใต้เฉลยแต่ละข้อ'),
        value: _keyExplain,
        onChanged: (v) => setState(() => _keyExplain = v),
      ),
      Wrap(spacing: 10, runSpacing: 10, children: [
        OutlinedButton.icon(
          onPressed: off ? null : () => _download('pdf', part: 'key'),
          icon: const Icon(Icons.fact_check_rounded),
          label: const Text('เฉลย PDF'),
        ),
        OutlinedButton.icon(
          onPressed: off ? null : () => _download('docx', part: 'key'),
          icon: const Icon(Icons.fact_check_outlined),
          label: const Text('เฉลย Word'),
        ),
      ]),
      const Padding(
        padding: EdgeInsets.only(top: 8),
        child: Text('AI แค่ร่างข้อสอบ ตรวจโจทย์และเฉลยทุกข้อก่อนพิมพ์แจกนักเรียน • ไฟล์สร้างใหม่ทุกครั้งที่กดดาวน์โหลด ไม่เก็บไว้ในระบบ',
            style: TextStyle(fontSize: 12, color: Colors.black54)),
      ),
      if (!canDownload)
        const Padding(
          padding: EdgeInsets.only(top: 8),
          child: Text('บัญชีผู้ใช้นี้ดูบนหน้าจอได้อย่างเดียว ดาวน์โหลดไฟล์ไม่ได้', style: TextStyle(color: Colors.black54, fontSize: 13)),
        ),
    ]);
  }

  String _pts(double v) => v == v.roundToDouble() ? v.toStringAsFixed(0) : v.toStringAsFixed(1);
}
