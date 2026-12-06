import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import '../services/api_service.dart';

const List<String> _thaiMonthsFull = [
  '',
  'มกราคม',
  'กุมภาพันธ์',
  'มีนาคม',
  'เมษายน',
  'พฤษภาคม',
  'มิถุนายน',
  'กรกฎาคม',
  'สิงหาคม',
  'กันยายน',
  'ตุลาคม',
  'พฤศจิกายน',
  'ธันวาคม',
];

const List<String> _formLeaveTypes = ['ลาป่วย', 'ลากิจ', 'ลาคลอด', 'ลาอุปสมบท'];

const Map<String, String> _checkboxLabels = {
  'ลาป่วย': 'ป่วย',
  'ลากิจ': 'กิจส่วนตัว',
  'ลาคลอด': 'คลอดบุตร',
  'ลาอุปสมบท': 'อุปสมบท',
};

const Map<String, String> _tableRowLabels = {
  'ลาป่วย': 'ลาป่วย',
  'ลากิจ': 'ลากิจส่วนตัว',
  'ลาคลอด': 'ลาคลอด',
  'ลาอุปสมบท': 'ลาอุปสมบท',
};

const Map<String, String> _defaultSubjects = {
  'ลาป่วย': 'ขออนุญาตลาป่วย',
  'ลากิจ': 'ขออนุญาตลากิจส่วนตัว',
  'ลาคลอด': 'ขออนุญาตลาคลอดบุตร',
  'ลาอุปสมบท': 'ขออนุญาตลาอุปสมบท',
};

/// แบบฟอร์มใบลาป่วย ลากิจส่วนตัว ลาคลอด และลาอุปสมบท ตามแบบฟอร์มราชการของโรงเรียน
/// พร้อมตารางคำนวณ ลามาแล้ว / ลาครั้งนี้ / รวม (วัน-ครั้ง) อัตโนมัติครบทุกช่องทันทีที่กรอก
class OfficialLeaveForm extends StatefulWidget {
  final ApiService apiService;
  final Map<String, dynamic>? initialItem;
  final bool isEdit;
  final bool allowModeSwitch;
  final String? initialMode; // 'leave' or 'late'
  final VoidCallback? onSaved;
  final VoidCallback? onCancel;

  const OfficialLeaveForm({
    super.key,
    required this.apiService,
    this.initialItem,
    this.isEdit = false,
    this.allowModeSwitch = true,
    this.initialMode,
    this.onSaved,
    this.onCancel,
  });

  @override
  State<OfficialLeaveForm> createState() => _OfficialLeaveFormState();
}

class _OfficialLeaveFormState extends State<OfficialLeaveForm> {
  String _mode = 'leave'; // 'leave' = แบบฟอร์มใบลาราชการ, 'late' = ขอเข้าสาย
  String _leaveType = 'ลาป่วย';

  String _targetTeacherCode = '';
  String _targetTeacherName = '';
  List<Map<String, dynamic>> _teachers = [];

  bool _loadingCtx = true;
  String? _ctxError;
  Map<String, dynamic> _ctx = const {};

  // Form fields matching official paper form
  final _writtenAtCtrl = TextEditingController();
  DateTime _writtenDate = DateTime.now();
  final _subjectCtrl = TextEditingController();
  bool _subjectTouched = false;
  final _positionCtrl = TextEditingController(text: 'ครู');
  final _reasonCtrl = TextEditingController();
  DateTime _startDate = DateTime.now();
  DateTime _endDate = DateTime.now();
  final _contactAddressCtrl = TextEditingController();
  final _contactPhoneCtrl = TextEditingController();

  // Optional manual override for "ครั้งสุดท้าย" (if taken before system existed)
  bool _manualLastLeave = false;
  String _manualLastType = '';
  DateTime? _manualLastStart;
  DateTime? _manualLastEnd;

  // Office registration block (top-right, editable by personnel head / admin)
  bool _showOfficeFields = false;
  final _receiptNoCtrl = TextEditingController();
  DateTime? _receiptDate;
  final _receiptTimeCtrl = TextEditingController();
  final _receivedByCtrl = TextEditingController();

  // Late arrival mode fields
  TimeOfDay _arrivalTime = const TimeOfDay(hour: 9, minute: 0);

  bool _isSaving = false;

  bool get _canEditOthers => widget.apiService.isPersonnelHead || widget.apiService.isAdmin;

  int get _leaveId => (widget.initialItem?['id'] as int?) ?? 0;

  @override
  void initState() {
    super.initState();
    _initFromProps();
    _fetchContext();
  }

  void _initFromProps() {
    final user = widget.apiService.currentUser;
    final item = widget.initialItem;

    _targetTeacherCode = (item?['teacher_code']?.toString() ?? user?.code ?? '').trim();
    _targetTeacherName = (item?['teacher_name']?.toString() ?? user?.name ?? '').trim();

    final rawType = (item?['leave_type']?.toString() ?? '').trim();
    if (widget.initialMode == 'late' || rawType == 'ขอเข้าสาย') {
      _mode = 'late';
      _leaveType = 'ลาป่วย';
    } else {
      _mode = 'leave';
      if (_formLeaveTypes.contains(rawType)) {
        _leaveType = rawType;
      } else if (rawType == 'ลากิจส่วนตัว') {
        _leaveType = 'ลากิจ';
      } else {
        _leaveType = 'ลาป่วย';
      }
    }

    _startDate = DateTime.tryParse(item?['start_date']?.toString() ?? '') ?? DateTime.now();
    _endDate = DateTime.tryParse(item?['end_date']?.toString() ?? '') ?? _startDate;
    if (_endDate.isBefore(_startDate)) _endDate = _startDate;

    final rawTime = item?['expected_arrival_time']?.toString() ?? item?['late_time']?.toString() ?? '';
    if (rawTime.contains(':')) {
      final p = rawTime.split(':');
      _arrivalTime = TimeOfDay(
        hour: int.tryParse(p[0]) ?? 9,
        minute: int.tryParse(p[1]) ?? 0,
      );
    }

    if (widget.isEdit && item != null) {
      _writtenAtCtrl.text = (item['written_at']?.toString() ?? '').trim();
      _writtenDate = DateTime.tryParse(item['written_date']?.toString() ?? '') ?? _startDate;
      final savedSubj = (item['subject']?.toString() ?? '').trim();
      _subjectCtrl.text = savedSubj.isNotEmpty ? savedSubj : (_defaultSubjects[_leaveType] ?? '');
      _subjectTouched = savedSubj.isNotEmpty && savedSubj != _defaultSubjects[_leaveType];
      _positionCtrl.text = (item['position']?.toString() ?? '').trim().isEmpty
          ? 'ครู'
          : item['position'].toString().trim();
      _reasonCtrl.text = item['reason']?.toString() ?? '';
      _contactAddressCtrl.text = item['contact_address']?.toString() ?? '';
      _contactPhoneCtrl.text = item['contact_phone']?.toString() ?? item['phone']?.toString() ?? '';

      _receiptNoCtrl.text = item['receipt_no']?.toString() ?? '';
      _receiptDate = DateTime.tryParse(item['receipt_date']?.toString() ?? '');
      _receiptTimeCtrl.text = item['receipt_time']?.toString() ?? '';
      _receivedByCtrl.text = item['received_by']?.toString() ?? '';
      if (_receiptNoCtrl.text.isNotEmpty || _receivedByCtrl.text.isNotEmpty) {
        _showOfficeFields = true;
      }
    } else {
      _subjectCtrl.text = _defaultSubjects[_leaveType] ?? 'ขออนุญาตลาป่วย';
      _reasonCtrl.text = item?['reason']?.toString() ?? '';
    }
  }

  @override
  void dispose() {
    _writtenAtCtrl.dispose();
    _subjectCtrl.dispose();
    _positionCtrl.dispose();
    _reasonCtrl.dispose();
    _contactAddressCtrl.dispose();
    _contactPhoneCtrl.dispose();
    _receiptNoCtrl.dispose();
    _receiptTimeCtrl.dispose();
    _receivedByCtrl.dispose();
    super.dispose();
  }

  Future<void> _fetchContext({bool applyDefaults = true}) async {
    setState(() {
      _loadingCtx = true;
      _ctxError = null;
    });
    try {
      final data = await widget.apiService.getLeaveFormContext(
        teacherCode: _targetTeacherCode.isNotEmpty ? _targetTeacherCode : null,
        excludeId: widget.isEdit && _leaveId > 0 ? _leaveId : null,
      );
      if (!mounted) return;
      final list = ((data['teachers'] as List?) ?? const [])
          .map((e) => Map<String, dynamic>.from(e as Map))
          .toList();
      setState(() {
        _ctx = data;
        if (list.isNotEmpty) _teachers = list;
        final resolvedName = (data['teacher_name']?.toString() ?? '').trim();
        if (resolvedName.isNotEmpty) _targetTeacherName = resolvedName;

        if (applyDefaults && !widget.isEdit) {
          if (_writtenAtCtrl.text.trim().isEmpty) {
            _writtenAtCtrl.text = (data['default_written_at']?.toString() ?? '').trim();
          }
          _positionCtrl.text = (data['default_position']?.toString() ?? 'ครู').trim();
          _contactAddressCtrl.text = (data['default_contact_address']?.toString() ?? '').trim();
          _contactPhoneCtrl.text = (data['default_contact_phone']?.toString() ?? '').trim();
        } else if (widget.isEdit && _writtenAtCtrl.text.trim().isEmpty) {
          _writtenAtCtrl.text = (data['default_written_at']?.toString() ?? '').trim();
        }
        _loadingCtx = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _ctxError = e.toString().replaceFirst('Exception: ', '');
        _loadingCtx = false;
      });
    }
  }

  void _selectLeaveType(String type) {
    setState(() {
      _leaveType = type;
      if (!_subjectTouched || _subjectCtrl.text.trim().isEmpty) {
        _subjectCtrl.text = _defaultSubjects[type] ?? '';
        _subjectTouched = false;
      }
    });
  }

  int _calcDays(DateTime start, DateTime end) {
    final s = DateTime(start.year, start.month, start.day);
    final e = DateTime(end.year, end.month, end.day);
    if (e.isBefore(s)) return 1;
    return e.difference(s).inDays + 1;
  }

  int get _currentDays => _mode == 'late' ? 0 : _calcDays(_startDate, _endDate);

  String _thaiDay(DateTime d) => '${d.day}';
  String _thaiMonth(DateTime d) => _thaiMonthsFull[d.month];
  String _thaiYear(DateTime d) => '${d.year + 543}';
  String _thaiFullDate(DateTime d) => 'วันที่ ${d.day} เดือน ${_thaiMonthsFull[d.month]} พ.ศ. ${d.year + 543}';

  Map<String, int> _priorOf(String lt) {
    final priorMap = (_ctx['prior_stats'] as Map?) ?? const {};
    final entry = (priorMap[lt] as Map?) ?? const {};
    return {
      'days': (entry['days'] as num?)?.toInt() ?? 0,
      'times': (entry['times'] as num?)?.toInt() ?? 0,
    };
  }

  /// คำนวณตาราง 5 แถว x 6 ช่องตัวเลขแบบสด (Real-time)
  List<Map<String, dynamic>> _computeSummaryRows() {
    final rows = <Map<String, dynamic>>[];
    var sumPD = 0, sumPT = 0, sumTD = 0, sumTT = 0, sumRD = 0, sumRT = 0;
    final daysNow = _currentDays;

    for (final lt in _formLeaveTypes) {
      final pr = _priorOf(lt);
      final pd = pr['days']!;
      final pt = pr['times']!;
      final active = _mode == 'leave' && _leaveType == lt && daysNow > 0;
      final td = active ? daysNow : 0;
      final tt = active ? 1 : 0;
      final rd = pd + td;
      final rt = pt + tt;

      sumPD += pd;
      sumPT += pt;
      sumTD += td;
      sumTT += tt;
      sumRD += rd;
      sumRT += rt;

      rows.add({
        'type': lt,
        'label': _tableRowLabels[lt] ?? lt,
        'active': active,
        'prior_days': pd,
        'prior_times': pt,
        'this_days': td,
        'this_times': tt,
        'total_days': rd,
        'total_times': rt,
      });
    }

    rows.add({
      'type': 'รวม',
      'label': 'รวม',
      'active': false,
      'is_total': true,
      'prior_days': sumPD,
      'prior_times': sumPT,
      'this_days': sumTD,
      'this_times': sumTT,
      'total_days': sumRD,
      'total_times': sumRT,
    });
    return rows;
  }

  String _lastLeaveCategory(String? lt) {
    if (lt == 'ลาป่วย') return 'ป่วย';
    if (lt == 'ลากิจ' || lt == 'ลากิจส่วนตัว') return 'กิจส่วนตัว';
    if (lt == 'ลาคลอด' || lt == 'ลาอุปสมบท' || lt == 'คลอดบุตรหรือลาอุปสมบท') {
      return 'คลอดบุตรหรือลาอุปสมบท';
    }
    return '';
  }

  Future<void> _pickDate({
    required DateTime initial,
    DateTime? firstDate,
    required ValueChanged<DateTime> onPicked,
  }) async {
    final picked = await showDatePicker(
      context: context,
      initialDate: initial,
      firstDate: firstDate ?? DateTime.now().subtract(const Duration(days: 730)),
      lastDate: DateTime.now().add(const Duration(days: 730)),
    );
    if (picked != null) onPicked(picked);
  }

  Future<void> _submit() async {
    final reason = _reasonCtrl.text.trim();
    if (reason.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          backgroundColor: Color(0xFFB91C1C),
          content: Text('กรุณาระบุสาเหตุการลาในช่อง "เนื่องจาก"'),
        ),
      );
      return;
    }

    setState(() => _isSaving = true);
    try {
      final fmt = DateFormat('yyyy-MM-dd');
      final sStr = fmt.format(_startDate);
      final eStr = _mode == 'late' ? sStr : fmt.format(_endDate);
      final wStr = fmt.format(_writtenDate);
      final timeStr =
          '${_arrivalTime.hour.toString().padLeft(2, '0')}:${_arrivalTime.minute.toString().padLeft(2, '0')}';

      String? llType;
      String? llStart;
      String? llEnd;
      int? llDays;
      if (_manualLastLeave && _manualLastType.isNotEmpty && _manualLastStart != null) {
        llType = _manualLastType;
        llStart = fmt.format(_manualLastStart!);
        final me = _manualLastEnd ?? _manualLastStart!;
        llEnd = fmt.format(me);
        llDays = _calcDays(_manualLastStart!, me);
      }

      final rcDateStr = _receiptDate != null ? fmt.format(_receiptDate!) : '';

      if (widget.isEdit && _leaveId > 0) {
        await widget.apiService.updateLeave(
          _leaveId,
          leaveType: _mode == 'late' ? 'ขอเข้าสาย' : _leaveType,
          startDate: sStr,
          endDate: eStr,
          expectedArrivalTime: _mode == 'late' ? timeStr : '',
          reason: reason,
          contactPhone: _contactPhoneCtrl.text.trim(),
          writtenAt: _writtenAtCtrl.text.trim(),
          writtenDate: wStr,
          subject: _subjectCtrl.text.trim(),
          position: _positionCtrl.text.trim().isEmpty ? 'ครู' : _positionCtrl.text.trim(),
          contactAddress: _contactAddressCtrl.text.trim(),
          lastLeaveType: llType,
          lastLeaveStart: llStart,
          lastLeaveEnd: llEnd,
          lastLeaveDays: llDays,
          receiptNo: _canEditOthers ? _receiptNoCtrl.text.trim() : null,
          receiptDate: _canEditOthers ? rcDateStr : null,
          receiptTime: _canEditOthers ? _receiptTimeCtrl.text.trim() : null,
          receivedBy: _canEditOthers ? _receivedByCtrl.text.trim() : null,
        );
      } else {
        await widget.apiService.createLeave(
          leaveType: _mode == 'late' ? 'ขอเข้าสาย' : _leaveType,
          startDate: sStr,
          endDate: eStr,
          expectedArrivalTime: _mode == 'late' ? timeStr : null,
          reason: reason,
          contactPhone: _contactPhoneCtrl.text.trim().isEmpty ? null : _contactPhoneCtrl.text.trim(),
          teacherCode: _canEditOthers ? _targetTeacherCode : null,
          teacherName: _canEditOthers ? _targetTeacherName : null,
          writtenAt: _writtenAtCtrl.text.trim(),
          writtenDate: wStr,
          subject: _subjectCtrl.text.trim(),
          position: _positionCtrl.text.trim().isEmpty ? 'ครู' : _positionCtrl.text.trim(),
          contactAddress: _contactAddressCtrl.text.trim(),
          lastLeaveType: llType,
          lastLeaveStart: llStart,
          lastLeaveEnd: llEnd,
          lastLeaveDays: llDays,
          receiptNo: _canEditOthers ? _receiptNoCtrl.text.trim() : null,
          receiptDate: _canEditOthers ? rcDateStr : null,
          receiptTime: _canEditOthers ? _receiptTimeCtrl.text.trim() : null,
          receivedBy: _canEditOthers ? _receivedByCtrl.text.trim() : null,
        );
      }

      if (!mounted) return;
      setState(() => _isSaving = false);
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          backgroundColor: const Color(0xFF15803D),
          content: Text(
            widget.isEdit
                ? 'บันทึกการแก้ไขใบลาของ $_targetTeacherName เรียบร้อยแล้ว'
                : 'บันทึก${_mode == 'late' ? 'คำขอเข้าสาย' : 'ใบลา'}ของ $_targetTeacherName เรียบร้อยแล้ว',
          ),
        ),
      );
      if (!widget.isEdit && widget.onCancel == null) {
        // Reset reason for next submission and refresh stats immediately so bottom table updates!
        _reasonCtrl.clear();
        await _fetchContext(applyDefaults: false);
      }
      widget.onSaved?.call();
    } catch (e) {
      if (!mounted) return;
      setState(() => _isSaving = false);
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          backgroundColor: const Color(0xFFB91C1C),
          content: Text('บันทึกไม่สำเร็จ: ${e.toString().replaceFirst('Exception: ', '')}'),
        ),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    final narrow = MediaQuery.of(context).size.width < 760;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (_canEditOthers && !widget.isEdit && _teachers.isNotEmpty) ...[
          _buildTeacherPickerBar(),
          const SizedBox(height: 14),
        ],
        if (widget.allowModeSwitch) ...[
          _buildModeSwitchBar(narrow),
          const SizedBox(height: 14),
        ],
        if (_ctxError != null)
          Container(
            margin: const EdgeInsets.only(bottom: 12),
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
            decoration: BoxDecoration(
              color: const Color(0xFFFEF2F2),
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: const Color(0xFFFECACA)),
            ),
            child: Row(
              children: [
                const Icon(Icons.error_outline_rounded, color: Color(0xFFB91C1C), size: 20),
                const SizedBox(width: 10),
                Expanded(
                  child: Text(
                    'โหลดสถิติสะสมไม่สำเร็จ: $_ctxError',
                    style: const TextStyle(color: Color(0xFF991B1B), fontSize: 13.5, height: 1.5),
                  ),
                ),
                TextButton(
                  onPressed: () => _fetchContext(applyDefaults: false),
                  child: const Text('ลองใหม่'),
                ),
              ],
            ),
          ),
        if (_mode == 'late') _buildLateArrivalSheet(narrow) else _buildOfficialLeavePaper(narrow),
      ],
    );
  }

  Widget _buildTeacherPickerBar() {
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: const Color(0xFFF0FDF4),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: const Color(0xFF86EFAC)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Icon(Icons.how_to_reg_rounded, color: Color(0xFF15803D), size: 20),
              const SizedBox(width: 8),
              const Expanded(
                child: Text(
                  'เลือกครูผู้ขอลา (สิทธิ์หัวหน้างานบุคคล — ตารางสถิติด้านล่างจะคำนวณตามครูที่เลือกอัตโนมัติ)',
                  style: TextStyle(
                    fontWeight: FontWeight.w700,
                    fontSize: 13.5,
                    color: Color(0xFF14532D),
                    height: 1.45,
                  ),
                ),
              ),
              if (_loadingCtx)
                const SizedBox(
                  width: 16,
                  height: 16,
                  child: CircularProgressIndicator(strokeWidth: 2, color: Color(0xFF15803D)),
                ),
            ],
          ),
          const SizedBox(height: 10),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: _teachers.map((t) {
              final code = t['teacher_code']?.toString() ?? '';
              final name = t['teacher_name']?.toString() ?? '';
              final selected = code == _targetTeacherCode;
              return ChoiceChip(
                label: Text(
                  name,
                  style: TextStyle(
                    fontSize: 13,
                    height: 1.4,
                    fontWeight: selected ? FontWeight.w700 : FontWeight.w500,
                    color: selected ? Colors.white : const Color(0xFF1E293B),
                  ),
                ),
                selected: selected,
                selectedColor: const Color(0xFF15803D),
                backgroundColor: Colors.white,
                side: BorderSide(color: selected ? const Color(0xFF15803D) : const Color(0xFFCBD5E1)),
                onSelected: (v) {
                  if (!v || code == _targetTeacherCode) return;
                  setState(() {
                    _targetTeacherCode = code;
                    _targetTeacherName = name;
                    _manualLastLeave = false;
                  });
                  _fetchContext(applyDefaults: true);
                },
              );
            }).toList(),
          ),
        ],
      ),
    );
  }

  Widget _buildModeSwitchBar(bool narrow) {
    return Wrap(
      alignment: WrapAlignment.spaceBetween,
      crossAxisAlignment: WrapCrossAlignment.center,
      spacing: 12,
      runSpacing: 10,
      children: [
        SegmentedButton<String>(
          segments: [
            ButtonSegment(
              value: 'leave',
              icon: const Icon(Icons.description_outlined, size: 18),
              label: Text(
                narrow ? 'แบบฟอร์มใบลา' : 'ใบลาป่วย / ลากิจส่วนตัว / ลาคลอด / ลาอุปสมบท',
                style: const TextStyle(height: 1.4),
              ),
            ),
            const ButtonSegment(
              value: 'late',
              icon: Icon(Icons.schedule_rounded, size: 18),
              label: Text('แจ้งขอเข้าสาย (ขส)', style: TextStyle(height: 1.4)),
            ),
          ],
          selected: {_mode},
          onSelectionChanged: (s) => setState(() => _mode = s.first),
        ),
        if (_mode == 'leave')
          Text(
            'กรอกเฉพาะช่องที่มีกรอบ — ช่องตารางรวมด้านล่างคำนวณให้อัตโนมัติ',
            style: const TextStyle(fontSize: 12.5, color: Color(0xFF475569), height: 1.45),
          ),
      ],
    );
  }

  Widget _buildOfficialLeavePaper(bool narrow) {
    final schoolName = (_ctx['school_name']?.toString() ?? '').trim();
    final areaOffice = (_ctx['area_office']?.toString() ?? '').trim();
    final directorTitle = (_ctx['director_title']?.toString() ?? 'ผู้อำนวยการ$schoolName').trim();
    final directorName = (_ctx['director_name']?.toString() ?? '').trim();
    final reviewerName = (_ctx['reviewer_name']?.toString() ?? '').trim();
    final reviewerPos = (_ctx['reviewer_position']?.toString() ?? 'หัวหน้างานบุคคล').trim();

    final summaryRows = _computeSummaryRows();

    // Last leave resolution
    final rawLast = _ctx['last_leave'] is Map
        ? Map<String, dynamic>.from(_ctx['last_leave'] as Map)
        : null;
    String llCat = '';
    DateTime? llStart;
    DateTime? llEnd;
    int llDays = 0;

    if (widget.isEdit &&
        widget.initialItem != null &&
        (widget.initialItem!['last_leave_start']?.toString() ?? '').isNotEmpty &&
        !_manualLastLeave) {
      llCat = _lastLeaveCategory(widget.initialItem!['last_leave_type']?.toString());
      llStart = DateTime.tryParse(widget.initialItem!['last_leave_start'].toString());
      llEnd = DateTime.tryParse(widget.initialItem!['last_leave_end']?.toString() ?? '') ?? llStart;
      llDays = (widget.initialItem!['last_leave_days'] as num?)?.toInt() ??
          (llStart != null && llEnd != null ? _calcDays(llStart, llEnd) : 0);
    } else if (_manualLastLeave) {
      llCat = _lastLeaveCategory(_manualLastType);
      llStart = _manualLastStart;
      llEnd = _manualLastEnd ?? _manualLastStart;
      llDays = (llStart != null && llEnd != null) ? _calcDays(llStart, llEnd) : 0;
    } else if (rawLast != null) {
      llCat = rawLast['category']?.toString() ?? _lastLeaveCategory(rawLast['leave_type']?.toString());
      llStart = DateTime.tryParse(rawLast['start_date']?.toString() ?? '');
      llEnd = DateTime.tryParse(rawLast['end_date']?.toString() ?? '') ?? llStart;
      llDays = (rawLast['days_count'] as num?)?.toInt() ?? 0;
    }

    final approvalStatus = widget.initialItem?['status']?.toString() ?? 'pending';

    return Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 900),
        child: Container(
          padding: EdgeInsets.symmetric(horizontal: narrow ? 16 : 40, vertical: narrow ? 20 : 34),
          decoration: BoxDecoration(
            color: Colors.white,
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: const Color(0xFFCBD5E1), width: 1.2),
            boxShadow: [
              BoxShadow(
                color: const Color(0xFF0F172A).withValues(alpha: 0.05),
                blurRadius: 18,
                offset: const Offset(0, 6),
              ),
            ],
          ),
          child: DefaultTextStyle(
            style: const TextStyle(
              fontSize: 15,
              height: 1.55,
              color: Color(0xFF0F172A),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                // 1. หัวเรื่องใบลา
                const Text(
                  'ใบลาป่วย ลากิจส่วนตัว ลาคลอด และลาอุปสมบท',
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    fontSize: 20,
                    fontWeight: FontWeight.w800,
                    color: Color(0xFF0F172A),
                    height: 1.45,
                  ),
                ),
                const SizedBox(height: 14),

                // 2. กรอบลงรับมุมขวาบน (ชื่อโรงเรียน / เลขที่รับ / วันที่ เวลา / ผู้รับ)
                Align(
                  alignment: Alignment.centerRight,
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(maxWidth: 360),
                    child: _buildOfficeReceiptBox(schoolName),
                  ),
                ),
                const SizedBox(height: 14),

                // 3. เขียนที่ & วันที่ เดือน พ.ศ.
                Align(
                  alignment: Alignment.centerRight,
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(maxWidth: 420),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        const Text('เขียนที่ ', style: TextStyle(fontWeight: FontWeight.w600)),
                        const SizedBox(width: 6),
                        Expanded(
                          child: _inlineField(
                            controller: _writtenAtCtrl,
                            hint: schoolName,
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
                const SizedBox(height: 10),
                Align(
                  alignment: narrow ? Alignment.centerLeft : Alignment.center,
                  child: Wrap(
                    crossAxisAlignment: WrapCrossAlignment.center,
                    spacing: 8,
                    runSpacing: 6,
                    children: [
                      const Text('วันที่เขียนใบลา:'),
                      _dateOutlineButton(
                        label: _thaiFullDate(_writtenDate),
                        onTap: () => _pickDate(
                          initial: _writtenDate,
                          onPicked: (d) => setState(() => _writtenDate = d),
                        ),
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: 16),

                // 4. เรื่อง & เรียน
                Row(
                  crossAxisAlignment: CrossAxisAlignment.center,
                  children: [
                    const Text('เรื่อง ', style: TextStyle(fontWeight: FontWeight.w700)),
                    const SizedBox(width: 8),
                    Expanded(
                      child: _inlineField(
                        controller: _subjectCtrl,
                        hint: 'ระบุเรื่องที่ขอลา...',
                        onChanged: (_) => _subjectTouched = true,
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                Text(
                  'เรียน  $directorTitle',
                  style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 15.5, height: 1.5),
                ),
                const SizedBox(height: 14),

                // 5. ข้าพเจ้า ... ตำแหน่ง ... โรงเรียน ... สังกัด ...
                Wrap(
                  crossAxisAlignment: WrapCrossAlignment.center,
                  spacing: 10,
                  runSpacing: 10,
                  children: [
                    SizedBox(width: narrow ? 0 : 36),
                    const Text('ข้าพเจ้า'),
                    Container(
                      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                      decoration: BoxDecoration(
                        color: const Color(0xFFF8FAFC),
                        borderRadius: BorderRadius.circular(8),
                        border: Border.all(color: const Color(0xFFCBD5E1)),
                      ),
                      child: Text(
                        _targetTeacherName.isEmpty ? '-' : _targetTeacherName,
                        style: const TextStyle(fontWeight: FontWeight.w700, color: Color(0xFF0F172A)),
                      ),
                    ),
                    const Text('ตำแหน่ง'),
                    SizedBox(
                      width: 200,
                      child: _inlineField(
                        controller: _positionCtrl,
                        hint: 'เช่น ครู, ครูชำนาญการ',
                      ),
                    ),
                    Text(schoolName, style: const TextStyle(fontWeight: FontWeight.w600)),
                  ],
                ),
                const SizedBox(height: 8),
                Text(
                  'สังกัด$areaOffice กระทรวงศึกษาธิการ',
                  style: const TextStyle(color: Color(0xFF334155), height: 1.5),
                ),
                const SizedBox(height: 16),

                // 6. ขอลา [ ] ป่วย [ ] กิจส่วนตัว [ ] คลอดบุตร [ ] อุปสมบท + เนื่องจาก
                Container(
                  padding: const EdgeInsets.all(16),
                  decoration: BoxDecoration(
                    color: const Color(0xFFF8FAFC),
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: const Color(0xFFE2E8F0)),
                  ),
                  child: narrow
                      ? Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            const Text('ขอลา (เลือกประเภทการลา):', style: TextStyle(fontWeight: FontWeight.w700)),
                            const SizedBox(height: 8),
                            Wrap(
                              spacing: 10,
                              runSpacing: 8,
                              children: _formLeaveTypes.map(_buildOfficialCheckboxTile).toList(),
                            ),
                            const SizedBox(height: 12),
                            const Text('เนื่องจาก:', style: TextStyle(fontWeight: FontWeight.w700)),
                            const SizedBox(height: 6),
                            _multilineReasonField(),
                          ],
                        )
                      : Row(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            const Padding(
                              padding: EdgeInsets.only(top: 10, right: 14),
                              child: Text('ขอลา', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 15.5)),
                            ),
                            SizedBox(
                              width: 190,
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: _formLeaveTypes.map(_buildOfficialCheckboxTile).toList(),
                              ),
                            ),
                            const SizedBox(width: 16),
                            Expanded(
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  const Text(
                                    'เนื่องจาก (ระบุสาเหตุการลา) *',
                                    style: TextStyle(fontWeight: FontWeight.w700, fontSize: 14),
                                  ),
                                  const SizedBox(height: 6),
                                  _multilineReasonField(),
                                ],
                              ),
                            ),
                          ],
                        ),
                ),
                const SizedBox(height: 16),

                // 7. ตั้งแต่วันที่ ... ถึงวันที่ ... มีกำหนด ... วัน
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
                  decoration: BoxDecoration(
                    color: const Color(0xFFFFFBEB),
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: const Color(0xFFFDE68A)),
                  ),
                  child: Wrap(
                    crossAxisAlignment: WrapCrossAlignment.center,
                    spacing: 10,
                    runSpacing: 10,
                    children: [
                      const Text('ตั้งแต่วันที่', style: TextStyle(fontWeight: FontWeight.w600)),
                      _dateOutlineButton(
                        label: '${_thaiDay(_startDate)} ${_thaiMonth(_startDate)} พ.ศ. ${_thaiYear(_startDate)}',
                        onTap: () => _pickDate(
                          initial: _startDate,
                          onPicked: (d) => setState(() {
                            _startDate = d;
                            if (_endDate.isBefore(_startDate)) _endDate = _startDate;
                          }),
                        ),
                      ),
                      const Text('ถึงวันที่', style: TextStyle(fontWeight: FontWeight.w600)),
                      _dateOutlineButton(
                        label: '${_thaiDay(_endDate)} ${_thaiMonth(_endDate)} พ.ศ. ${_thaiYear(_endDate)}',
                        onTap: () => _pickDate(
                          initial: _endDate.isBefore(_startDate) ? _startDate : _endDate,
                          firstDate: _startDate,
                          onPicked: (d) => setState(() => _endDate = d),
                        ),
                      ),
                      const Text('มีกำหนด', style: TextStyle(fontWeight: FontWeight.w600)),
                      Container(
                        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 6),
                        decoration: BoxDecoration(
                          color: const Color(0xFF0F172A),
                          borderRadius: BorderRadius.circular(8),
                        ),
                        child: Text(
                          '$_currentDays วัน',
                          style: const TextStyle(
                            color: Colors.white,
                            fontWeight: FontWeight.w800,
                            fontSize: 15,
                            fontFeatures: [FontFeature.tabularFigures()],
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: 16),

                // 8. ข้าพเจ้าได้ลา [ ] ป่วย [ ] กิจส่วนตัว [ ] คลอดบุตรหรือลาอุปสมบท ครั้งสุดท้าย (อัตโนมัติ)
                _buildLastLeaveSection(llCat, llStart, llEnd, llDays),
                const SizedBox(height: 16),

                // 9. ในระหว่างลาจะติดต่อข้าพเจ้าได้ที่ ...
                const Text(
                  'ในระหว่างลาจะติดต่อข้าพเจ้าได้ที่',
                  style: TextStyle(fontWeight: FontWeight.w700),
                ),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 12,
                  runSpacing: 10,
                  children: [
                    SizedBox(
                      width: narrow ? double.infinity : 500,
                      child: _inlineField(
                        controller: _contactAddressCtrl,
                        hint: 'ระบุที่อยู่ / สถานที่ติดต่อระหว่างลา...',
                        prefixIcon: Icons.place_outlined,
                      ),
                    ),
                    SizedBox(
                      width: narrow ? double.infinity : 260,
                      child: _inlineField(
                        controller: _contactPhoneCtrl,
                        hint: 'เบอร์โทรศัพท์ติดต่อ...',
                        prefixIcon: Icons.phone_outlined,
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 24),
                const Divider(height: 1, color: Color(0xFFE2E8F0)),
                const SizedBox(height: 20),

                // 10. ส่วนท้ายฟอร์ม: ซ้าย = ตารางสถิติการลา (เติมอัตโนมัติทุกช่อง) | ขวา = ลงชื่อและความเห็นผู้บังคับบัญชา
                if (narrow) ...[
                  _buildAutoSummaryTable(summaryRows),
                  const SizedBox(height: 20),
                  _buildApplicantAndSupervisorBlock(approvalStatus),
                ] else
                  Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Expanded(flex: 58, child: _buildAutoSummaryTable(summaryRows)),
                      const SizedBox(width: 24),
                      Expanded(flex: 42, child: _buildApplicantAndSupervisorBlock(approvalStatus)),
                    ],
                  ),

                const SizedBox(height: 20),
                // 11. ผู้ตรวจสอบ & ผู้อำนวยการ
                _buildBottomSignatoriesPreview(reviewerName, reviewerPos, directorName, directorTitle, narrow),

                const SizedBox(height: 24),
                // 12. ปุ่มบันทึกใบลา
                _buildActionFooter(),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildOfficeReceiptBox(String schoolName) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
      decoration: BoxDecoration(
        color: const Color(0xFFF8FAFC),
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: const Color(0xFFCBD5E1)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              Text(schoolName, style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13.5)),
              if (_canEditOthers)
                InkWell(
                  borderRadius: BorderRadius.circular(6),
                  onTap: () => setState(() => _showOfficeFields = !_showOfficeFields),
                  child: Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                    child: Text(
                      _showOfficeFields ? 'ซ่อนช่องลงรับ' : 'กรอกเลขรับหนังสือ',
                      style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: Color(0xFF15803D)),
                    ),
                  ),
                )
              else
                const Text(
                  'สำหรับงานบุคคลลงรับ',
                  style: TextStyle(fontSize: 11.5, color: Color(0xFF64748B)),
                ),
            ],
          ),
          if (_canEditOthers && _showOfficeFields) ...[
            const SizedBox(height: 8),
            Row(
              children: [
                Expanded(
                  child: _inlineField(controller: _receiptNoCtrl, hint: 'เลขที่รับ', dense: true),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: _inlineField(controller: _receiptTimeCtrl, hint: 'เวลา (เช่น 08:30)', dense: true),
                ),
              ],
            ),
            const SizedBox(height: 6),
            Row(
              children: [
                OutlinedButton(
                  style: OutlinedButton.styleFrom(
                    minimumSize: const Size(0, 36),
                    padding: const EdgeInsets.symmetric(horizontal: 10),
                  ),
                  onPressed: () => _pickDate(
                    initial: _receiptDate ?? DateTime.now(),
                    onPicked: (d) => setState(() => _receiptDate = d),
                  ),
                  child: Text(
                    _receiptDate == null
                        ? 'เลือกวันที่รับ'
                        : '${_thaiDay(_receiptDate!)} ${_thaiMonth(_receiptDate!)} ${_thaiYear(_receiptDate!)}',
                    style: const TextStyle(fontSize: 12.5),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: _inlineField(controller: _receivedByCtrl, hint: 'ผู้รับ', dense: true),
                ),
              ],
            ),
          ] else ...[
            const SizedBox(height: 2),
            Text(
              'เลขที่รับ: ${_receiptNoCtrl.text.isEmpty ? "........................." : _receiptNoCtrl.text}',
              style: const TextStyle(fontSize: 12.5, color: Color(0xFF475569)),
            ),
            Text(
              'วันที่: ${_receiptDate == null ? ".................." : "${_thaiDay(_receiptDate!)} ${_thaiMonth(_receiptDate!)} ${_thaiYear(_receiptDate!)}"}  เวลา: ${_receiptTimeCtrl.text.isEmpty ? "..........." : _receiptTimeCtrl.text}',
              style: const TextStyle(fontSize: 12.5, color: Color(0xFF475569)),
            ),
            Text(
              'ผู้รับ: ${_receivedByCtrl.text.isEmpty ? "........................." : _receivedByCtrl.text}',
              style: const TextStyle(fontSize: 12.5, color: Color(0xFF475569)),
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildOfficialCheckboxTile(String type) {
    final selected = _leaveType == type;
    final label = _checkboxLabels[type] ?? type;
    return InkWell(
      borderRadius: BorderRadius.circular(8),
      onTap: () => _selectLeaveType(type),
      child: ConstrainedBox(
        constraints: const BoxConstraints(minHeight: 44),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 6),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Container(
                width: 22,
                height: 22,
                decoration: BoxDecoration(
                  color: selected ? const Color(0xFF0F172A) : Colors.white,
                  borderRadius: BorderRadius.circular(4),
                  border: Border.all(
                    color: selected ? const Color(0xFF0F172A) : const Color(0xFF475569),
                    width: 1.8,
                  ),
                ),
                child: selected
                    ? const Icon(Icons.check_rounded, size: 16, color: Colors.white)
                    : null,
              ),
              const SizedBox(width: 10),
              Text(
                label,
                style: TextStyle(
                  fontSize: 15,
                  height: 1.45,
                  fontWeight: selected ? FontWeight.w800 : FontWeight.w500,
                  color: selected ? const Color(0xFF0F172A) : const Color(0xFF334155),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _multilineReasonField() {
    return TextField(
      controller: _reasonCtrl,
      maxLines: 3,
      minLines: 2,
      style: const TextStyle(fontSize: 14.5, height: 1.5),
      decoration: InputDecoration(
        hintText: 'ระบุสาเหตุ เช่น มีอาการไข้สูง ปวดศีรษะ / ไปติดต่อราชการ...',
        filled: true,
        fillColor: Colors.white,
        contentPadding: const EdgeInsets.all(12),
        border: OutlineInputBorder(
          borderRadius: BorderRadius.circular(8),
          borderSide: const BorderSide(color: Color(0xFFCBD5E1)),
        ),
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(8),
          borderSide: const BorderSide(color: Color(0xFFCBD5E1)),
        ),
      ),
    );
  }

  Widget _buildLastLeaveSection(String llCat, DateTime? llStart, DateTime? llEnd, int llDays) {
    Widget readOnlyBox(String text, bool checked) => Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Container(
              width: 18,
              height: 18,
              decoration: BoxDecoration(
                color: checked ? const Color(0xFF334155) : Colors.white,
                borderRadius: BorderRadius.circular(3),
                border: Border.all(color: const Color(0xFF475569), width: 1.4),
              ),
              child: checked ? const Icon(Icons.check_rounded, size: 13, color: Colors.white) : null,
            ),
            const SizedBox(width: 6),
            Text(
              text,
              style: TextStyle(
                fontSize: 14,
                fontWeight: checked ? FontWeight.w700 : FontWeight.w400,
                color: const Color(0xFF1E293B),
              ),
            ),
          ],
        );

    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: const Color(0xFFF8FAFC),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: const Color(0xFFE2E8F0)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            alignment: WrapAlignment.spaceBetween,
            crossAxisAlignment: WrapCrossAlignment.center,
            spacing: 12,
            runSpacing: 6,
            children: [
              Wrap(
                spacing: 14,
                runSpacing: 6,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  const Text('ข้าพเจ้าได้ลา', style: TextStyle(fontWeight: FontWeight.w600)),
                  readOnlyBox('ป่วย', llCat == 'ป่วย'),
                  readOnlyBox('กิจส่วนตัว', llCat == 'กิจส่วนตัว'),
                  readOnlyBox('คลอดบุตรหรือลาอุปสมบท', llCat == 'คลอดบุตรหรือลาอุปสมบท'),
                  const Text('ครั้งสุดท้าย', style: TextStyle(fontWeight: FontWeight.w600)),
                ],
              ),
              TextButton.icon(
                style: TextButton.styleFrom(
                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                  minimumSize: const Size(0, 34),
                ),
                onPressed: () => setState(() {
                  _manualLastLeave = !_manualLastLeave;
                  if (_manualLastLeave && _manualLastType.isEmpty) {
                    _manualLastType = 'ลาป่วย';
                    _manualLastStart ??= DateTime.now().subtract(const Duration(days: 7));
                    _manualLastEnd ??= _manualLastStart;
                  }
                }),
                icon: Icon(_manualLastLeave ? Icons.restart_alt_rounded : Icons.edit_calendar_rounded, size: 16),
                label: Text(
                  _manualLastLeave ? 'ใช้ข้อมูลอัตโนมัติจากระบบ' : 'ระบุเอง (กรณีลาก่อนเริ่มใช้ระบบ)',
                  style: const TextStyle(fontSize: 12.5),
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          if (_manualLastLeave)
            Wrap(
              spacing: 10,
              runSpacing: 8,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                DropdownButton<String>(
                  value: _manualLastType.isEmpty ? 'ลาป่วย' : _manualLastType,
                  items: const [
                    DropdownMenuItem(value: 'ลาป่วย', child: Text('ป่วย')),
                    DropdownMenuItem(value: 'ลากิจ', child: Text('กิจส่วนตัว')),
                    DropdownMenuItem(value: 'ลาคลอด', child: Text('คลอดบุตร/ลาอุปสมบท')),
                  ],
                  onChanged: (v) {
                    if (v != null) setState(() => _manualLastType = v);
                  },
                ),
                _dateOutlineButton(
                  label: _manualLastStart == null ? 'ตั้งแต่วันที่' : 'ตั้งแต่ ${_thaiFullDate(_manualLastStart!)}',
                  onTap: () => _pickDate(
                    initial: _manualLastStart ?? DateTime.now(),
                    onPicked: (d) => setState(() {
                      _manualLastStart = d;
                      if (_manualLastEnd == null || _manualLastEnd!.isBefore(d)) _manualLastEnd = d;
                    }),
                  ),
                ),
                _dateOutlineButton(
                  label: _manualLastEnd == null ? 'ถึงวันที่' : 'ถึง ${_thaiFullDate(_manualLastEnd!)}',
                  onTap: () => _pickDate(
                    initial: _manualLastEnd ?? _manualLastStart ?? DateTime.now(),
                    firstDate: _manualLastStart,
                    onPicked: (d) => setState(() => _manualLastEnd = d),
                  ),
                ),
                Text('มีกำหนด $llDays วัน', style: const TextStyle(fontWeight: FontWeight.w700)),
              ],
            )
          else if (llStart != null && llEnd != null)
            Text(
              'ตั้งแต่วันที่ ${_thaiDay(llStart)} เดือน ${_thaiMonth(llStart)} พ.ศ. ${_thaiYear(llStart)}   '
              'ถึงวันที่ ${_thaiDay(llEnd)} เดือน ${_thaiMonth(llEnd)} พ.ศ. ${_thaiYear(llEnd)}   '
              'มีกำหนด $llDays วัน  (ดึงจากประวัติในระบบอัตโนมัติ)',
              style: const TextStyle(fontSize: 13.5, color: Color(0xFF334155), height: 1.5),
            )
          else
            const Text(
              'ตั้งแต่วันที่  -  ถึงวันที่  -  มีกำหนด  -  วัน  (ยังไม่เคยมีประวัติการลาในระบบ)',
              style: TextStyle(fontSize: 13.5, color: Color(0xFF64748B), height: 1.5),
            ),
        ],
      ),
    );
  }

  /// ตารางสถิติการลาด้านล่างซ้าย: คำนวณและเติมให้อัตโนมัติครบทุกช่อง 100%
  Widget _buildAutoSummaryTable(List<Map<String, dynamic>> rows) {
    const borderSide = BorderSide(color: Color(0xFF1E293B), width: 1.0);
    const numStyle = TextStyle(
      fontSize: 14,
      fontFeatures: [FontFeature.tabularFigures()],
      color: Color(0xFF0F172A),
      height: 1.4,
    );

    Widget headerCell(String text, {double height = 34, Color bg = const Color(0xFFF1F5F9)}) {
      return Container(
        height: height,
        alignment: Alignment.center,
        padding: const EdgeInsets.symmetric(horizontal: 4),
        color: bg,
        child: Text(
          text,
          textAlign: TextAlign.center,
          style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 13, color: Color(0xFF0F172A), height: 1.3),
        ),
      );
    }

    Widget valCell(int val, {bool bold = false, bool highlight = false}) {
      return Container(
        height: 36,
        alignment: Alignment.center,
        color: highlight ? const Color(0xFFECFDF5) : null,
        child: Text(
          '$val',
          style: numStyle.copyWith(
            fontWeight: bold || highlight ? FontWeight.w800 : FontWeight.w500,
            color: highlight ? const Color(0xFF047857) : const Color(0xFF0F172A),
          ),
        ),
      );
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            const Icon(Icons.calculate_outlined, size: 18, color: Color(0xFF047857)),
            const SizedBox(width: 6),
            const Expanded(
              child: Text(
                'สถิติการลา (ระบบคำนวณและเติมให้อัตโนมัติทุกช่อง)',
                style: TextStyle(fontWeight: FontWeight.w800, fontSize: 14, color: Color(0xFF047857)),
              ),
            ),
            if (_loadingCtx)
              const SizedBox(
                width: 14,
                height: 14,
                child: CircularProgressIndicator(strokeWidth: 2),
              ),
          ],
        ),
        const SizedBox(height: 8),
        Container(
          decoration: BoxDecoration(
            border: Border.all(color: const Color(0xFF1E293B), width: 1.2),
          ),
          child: Column(
            children: [
              // Double-row table header matching the official paper form
              IntrinsicHeight(
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Expanded(
                      flex: 34,
                      child: Container(
                        alignment: Alignment.center,
                        color: const Color(0xFFF1F5F9),
                        padding: const EdgeInsets.all(6),
                        child: const Text(
                          'ประเภทการลา',
                          textAlign: TextAlign.center,
                          style: TextStyle(fontWeight: FontWeight.w800, fontSize: 13.5),
                        ),
                      ),
                    ),
                    Container(width: 1, color: const Color(0xFF1E293B)),
                    Expanded(
                      flex: 22,
                      child: Column(
                        children: [
                          headerCell('ลามาแล้ว', height: 30),
                          Container(height: 1, color: const Color(0xFF1E293B)),
                          Row(
                            children: [
                              Expanded(child: headerCell('วัน', height: 28)),
                              Container(width: 1, height: 28, color: const Color(0xFF1E293B)),
                              Expanded(child: headerCell('ครั้ง', height: 28)),
                            ],
                          ),
                        ],
                      ),
                    ),
                    Container(width: 1, color: const Color(0xFF1E293B)),
                    Expanded(
                      flex: 22,
                      child: Column(
                        children: [
                          headerCell('ลาครั้งนี้', height: 30, bg: const Color(0xFFECFDF5)),
                          Container(height: 1, color: const Color(0xFF1E293B)),
                          Row(
                            children: [
                              Expanded(child: headerCell('วัน', height: 28, bg: const Color(0xFFECFDF5))),
                              Container(width: 1, height: 28, color: const Color(0xFF1E293B)),
                              Expanded(child: headerCell('ครั้ง', height: 28, bg: const Color(0xFFECFDF5))),
                            ],
                          ),
                        ],
                      ),
                    ),
                    Container(width: 1, color: const Color(0xFF1E293B)),
                    Expanded(
                      flex: 22,
                      child: Column(
                        children: [
                          headerCell('รวม', height: 30),
                          Container(height: 1, color: const Color(0xFF1E293B)),
                          Row(
                            children: [
                              Expanded(child: headerCell('วัน', height: 28)),
                              Container(width: 1, height: 28, color: const Color(0xFF1E293B)),
                              Expanded(child: headerCell('ครั้ง', height: 28)),
                            ],
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
              ),
              // Body rows (5 rows: ลาป่วย, ลากิจส่วนตัว, ลาคลอด, ลาอุปสมบท, รวม)
              for (final r in rows) ...[
                Container(height: 1, color: const Color(0xFF1E293B)),
                Container(
                  color: r['is_total'] == true
                      ? const Color(0xFFF8FAFC)
                      : (r['active'] == true ? const Color(0xFFF0FDF4) : Colors.white),
                  child: Row(
                    children: [
                      Expanded(
                        flex: 34,
                        child: Container(
                          height: 36,
                          alignment: Alignment.centerLeft,
                          padding: const EdgeInsets.symmetric(horizontal: 10),
                          decoration: const BoxDecoration(border: Border(right: borderSide)),
                          child: Text(
                            r['label'].toString(),
                            style: TextStyle(
                              fontSize: 13.5,
                              fontWeight: (r['is_total'] == true || r['active'] == true)
                                  ? FontWeight.w800
                                  : FontWeight.w500,
                              color: const Color(0xFF0F172A),
                            ),
                          ),
                        ),
                      ),
                      Expanded(
                        flex: 11,
                        child: Container(
                          decoration: const BoxDecoration(border: Border(right: borderSide)),
                          child: valCell(r['prior_days'] as int, bold: r['is_total'] == true),
                        ),
                      ),
                      Expanded(
                        flex: 11,
                        child: Container(
                          decoration: const BoxDecoration(border: Border(right: borderSide)),
                          child: valCell(r['prior_times'] as int, bold: r['is_total'] == true),
                        ),
                      ),
                      Expanded(
                        flex: 11,
                        child: Container(
                          decoration: const BoxDecoration(border: Border(right: borderSide)),
                          child: valCell(
                            r['this_days'] as int,
                            bold: r['is_total'] == true,
                            highlight: r['active'] == true,
                          ),
                        ),
                      ),
                      Expanded(
                        flex: 11,
                        child: Container(
                          decoration: const BoxDecoration(border: Border(right: borderSide)),
                          child: valCell(
                            r['this_times'] as int,
                            bold: r['is_total'] == true,
                            highlight: r['active'] == true,
                          ),
                        ),
                      ),
                      Expanded(
                        flex: 11,
                        child: Container(
                          decoration: const BoxDecoration(border: Border(right: borderSide)),
                          child: valCell(
                            r['total_days'] as int,
                            bold: r['is_total'] == true || r['active'] == true,
                          ),
                        ),
                      ),
                      Expanded(
                        flex: 11,
                        child: valCell(
                          r['total_times'] as int,
                          bold: r['is_total'] == true || r['active'] == true,
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ],
          ),
        ),
      ],
    );
  }

  Widget _buildApplicantAndSupervisorBlock(String status) {
    Widget circleItem(String text, bool active) => Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Container(
              width: 18,
              height: 18,
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                color: active ? const Color(0xFF0F172A) : Colors.white,
                border: Border.all(color: const Color(0xFF334155), width: 1.5),
              ),
              child: active ? const Icon(Icons.check_rounded, size: 12, color: Colors.white) : null,
            ),
            const SizedBox(width: 6),
            Text(text, style: TextStyle(fontSize: 14, fontWeight: active ? FontWeight.w700 : FontWeight.w500)),
          ],
        );

    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: const Color(0xFFF8FAFC),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: const Color(0xFFE2E8F0)),
      ),
      child: Column(
        children: [
          const Text('ขอแสดงความนับถือ', style: TextStyle(fontWeight: FontWeight.w600)),
          const SizedBox(height: 18),
          const Text('ลงชื่อ .......................................................', style: TextStyle(color: Color(0xFF64748B))),
          Text(
            '( ${_targetTeacherName.isEmpty ? "........................................" : _targetTeacherName} )',
            textAlign: TextAlign.center,
            style: const TextStyle(fontWeight: FontWeight.w700),
          ),
          const SizedBox(height: 16),
          const Divider(height: 1),
          const SizedBox(height: 12),
          const Text('ความเห็นผู้บังคับบัญชา', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 14)),
          const SizedBox(height: 8),
          Wrap(
            spacing: 20,
            runSpacing: 8,
            alignment: WrapAlignment.center,
            children: [
              circleItem('อนุญาต', status == 'approved'),
              circleItem('ไม่อนุญาต', status == 'rejected'),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildBottomSignatoriesPreview(
    String reviewerName,
    String reviewerPos,
    String directorName,
    String directorTitle,
    bool narrow,
  ) {
    final left = Column(
      children: [
        const Text('ลงชื่อ ........................................ ผู้ตรวจสอบ', style: TextStyle(fontSize: 13.5, color: Color(0xFF475569))),
        Text(
          '( ${reviewerName.isEmpty ? "หัวหน้างานบุคคล" : reviewerName} )',
          style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600),
        ),
        Text('ตำแหน่ง $reviewerPos', style: const TextStyle(fontSize: 13, color: Color(0xFF64748B))),
      ],
    );
    final right = Column(
      children: [
        const Text('ลงชื่อ .................................................', style: TextStyle(fontSize: 13.5, color: Color(0xFF475569))),
        if (directorName.isNotEmpty)
          Text('( $directorName )', style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600)),
        Text(directorTitle, style: const TextStyle(fontSize: 13, color: Color(0xFF64748B))),
      ],
    );

    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
      decoration: BoxDecoration(
        color: const Color(0xFFF8FAFC),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: const Color(0xFFE2E8F0)),
      ),
      child: narrow
          ? Column(children: [left, const SizedBox(height: 14), right])
          : Row(
              children: [
                Expanded(child: left),
                Expanded(child: right),
              ],
            ),
    );
  }

  // โหมดขอเข้าสาย (ขส)
  Widget _buildLateArrivalSheet(bool narrow) {
    return Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 680),
        child: Container(
          padding: EdgeInsets.all(narrow ? 18 : 28),
          decoration: BoxDecoration(
            color: Colors.white,
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: const Color(0xFFCBD5E1)),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Container(
                    padding: const EdgeInsets.all(10),
                    decoration: BoxDecoration(
                      color: const Color(0xFFEFF6FF),
                      borderRadius: BorderRadius.circular(10),
                    ),
                    child: const Icon(Icons.schedule_rounded, color: Color(0xFF1D4ED8), size: 22),
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          'แบบแจ้งขอเข้าปฏิบัติราชการสาย (ขส) — $_targetTeacherName',
                          style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w800, height: 1.45),
                        ),
                        const Text(
                          'บันทึกวันที่ เวลาที่คาดว่าจะมาถึง และเหตุผลความจำเป็น',
                          style: TextStyle(fontSize: 13, color: Color(0xFF64748B), height: 1.45),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 20),
              Wrap(
                spacing: 16,
                runSpacing: 14,
                children: [
                  Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      const Text('วันที่ขอเข้าสาย', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 13.5)),
                      const SizedBox(height: 6),
                      _dateOutlineButton(
                        label: _thaiFullDate(_startDate),
                        onTap: () => _pickDate(
                          initial: _startDate,
                          onPicked: (d) => setState(() {
                            _startDate = d;
                            _endDate = d;
                          }),
                        ),
                      ),
                    ],
                  ),
                  Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      const Text('เวลาที่คาดว่าจะมาถึงโรงเรียน', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 13.5)),
                      const SizedBox(height: 6),
                      OutlinedButton.icon(
                        style: OutlinedButton.styleFrom(
                          minimumSize: const Size(150, 44),
                          foregroundColor: const Color(0xFF0F172A),
                          side: const BorderSide(color: Color(0xFF94A3B8)),
                        ),
                        onPressed: () async {
                          final picked = await showTimePicker(
                            context: context,
                            initialTime: _arrivalTime,
                            builder: (ctx, child) => MediaQuery(
                              data: MediaQuery.of(ctx).copyWith(alwaysUse24HourFormat: true),
                              child: child!,
                            ),
                          );
                          if (picked != null) setState(() => _arrivalTime = picked);
                        },
                        icon: const Icon(Icons.access_time_rounded, size: 18, color: Color(0xFF1D4ED8)),
                        label: Text(
                          '${_arrivalTime.hour.toString().padLeft(2, '0')}:${_arrivalTime.minute.toString().padLeft(2, '0')} น.',
                          style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 15),
                        ),
                      ),
                    ],
                  ),
                ],
              ),
              const SizedBox(height: 16),
              const Text('เนื่องจาก (เหตุผลการขอเข้าสาย) *', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 13.5)),
              const SizedBox(height: 6),
              _multilineReasonField(),
              const SizedBox(height: 14),
              const Text('เบอร์โทรศัพท์ติดต่อ (ถ้ามี)', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 13.5)),
              const SizedBox(height: 6),
              _inlineField(
                controller: _contactPhoneCtrl,
                hint: 'เบอร์โทรศัพท์ติดต่อ...',
                prefixIcon: Icons.phone_outlined,
              ),
              const SizedBox(height: 22),
              _buildActionFooter(),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildActionFooter() {
    return Wrap(
      alignment: WrapAlignment.end,
      spacing: 12,
      runSpacing: 10,
      children: [
        if (widget.onCancel != null)
          OutlinedButton(
            style: OutlinedButton.styleFrom(
              minimumSize: const Size(110, 46),
              padding: const EdgeInsets.symmetric(horizontal: 20),
            ),
            onPressed: _isSaving ? null : widget.onCancel,
            child: const Text('ยกเลิก'),
          ),
        FilledButton.icon(
          style: FilledButton.styleFrom(
            backgroundColor: const Color(0xFF15803D),
            minimumSize: const Size(190, 46),
            padding: const EdgeInsets.symmetric(horizontal: 24),
            shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
          ),
          onPressed: _isSaving ? null : _submit,
          icon: _isSaving
              ? const SizedBox(
                  width: 18,
                  height: 18,
                  child: CircularProgressIndicator(color: Colors.white, strokeWidth: 2),
                )
              : const Icon(Icons.check_circle_outline_rounded, size: 20),
          label: Text(
            widget.isEdit
                ? 'บันทึกการแก้ไข'
                : (_mode == 'late' ? 'บันทึกคำขอเข้าสาย' : 'ส่งใบลาและบันทึกสถิติ'),
            style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700, height: 1.4),
          ),
        ),
      ],
    );
  }

  Widget _inlineField({
    required TextEditingController controller,
    required String hint,
    IconData? prefixIcon,
    bool dense = false,
    ValueChanged<String>? onChanged,
  }) {
    return TextField(
      controller: controller,
      onChanged: onChanged,
      style: TextStyle(fontSize: dense ? 13 : 14.5, height: 1.45),
      decoration: InputDecoration(
        isDense: true,
        hintText: hint,
        prefixIcon: prefixIcon != null ? Icon(prefixIcon, size: 18) : null,
        filled: true,
        fillColor: Colors.white,
        contentPadding: EdgeInsets.symmetric(horizontal: 12, vertical: dense ? 8 : 11),
        border: OutlineInputBorder(
          borderRadius: BorderRadius.circular(8),
          borderSide: const BorderSide(color: Color(0xFFCBD5E1)),
        ),
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(8),
          borderSide: const BorderSide(color: Color(0xFFCBD5E1)),
        ),
      ),
    );
  }

  Widget _dateOutlineButton({required String label, required VoidCallback onTap}) {
    return OutlinedButton.icon(
      style: OutlinedButton.styleFrom(
        minimumSize: const Size(0, 44),
        foregroundColor: const Color(0xFF0F172A),
        backgroundColor: Colors.white,
        side: const BorderSide(color: Color(0xFF94A3B8)),
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
      ),
      onPressed: onTap,
      icon: const Icon(Icons.calendar_month_rounded, size: 18, color: Color(0xFF0F172A)),
      label: Text(label, style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 14, height: 1.4)),
    );
  }
}
