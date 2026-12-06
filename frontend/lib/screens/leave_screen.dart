import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';
import '../services/api_service.dart';
import '../models/school_theme_config.dart';
import '../widgets/teacher_attendance_grid.dart';
import '../widgets/official_leave_form.dart';

class LeaveScreen extends StatefulWidget {
  final ApiService apiService;

  const LeaveScreen({
    super.key,
    required this.apiService,
  });

  @override
  State<LeaveScreen> createState() => _LeaveScreenState();
}

class _LeaveScreenState extends State<LeaveScreen> {
  // 0: ตารางลงเวลาครู, 1: สถิติและประวัติการลาของฉัน, 2: รายการลาครูทุกคน & พิมพ์รายงาน
  int _currentView = 0;

  bool _isLoading = false;
  List<Map<String, dynamic>> _myLeaves = [];
  String? _errorMessage;

  // ตารางลงเวลาครู (GET /api/v1/leaves/attendance-grid)
  Map<String, dynamic>? _grid;
  bool _gridLoading = false;
  String? _gridError;
  String _period = 'week'; // week | month | term (เปิดมาที่รายสัปดาห์ ตามที่เจ้าของระบบเลือก)
  final Map<String, int> _periodIndex = {}; // ไม่มี = ช่วงที่มีวันนี้
  String _sortKey = ''; // เรียงตารางตามยอดรวม: '' | มา | ส | ขส | ล | ร

  // รายชื่อครูสำหรับตัวกรองในหน้ารายการลา
  List<Map<String, dynamic>> _allTeachers = [];

  // View 2: สรุปรายบุคคล (รายเดือน / รายภาคเรียน) & จัดการรายการลา
  List<Map<String, dynamic>> _allLeaves = [];
  bool _isLoadingAllLeaves = false;
  String _selectedFilterTeacherCode = 'all'; // 'all' or teacher code
  String _allLeavesSearchQuery = '';
  String _reportMode = 'month'; // 'month' | 'term'
  String? _reportTerm;
  String? _reportYear;
  String? _reportMonth;
  Map<String, dynamic>? _periodSummary;
  bool _loadingPeriodSummary = false;
  String? _periodSummaryError;

  /// ลงข้อมูลแทนครูคนอื่นได้: หัวหน้างานบุคคล / ผู้ดูแลระบบ
  bool get _canEditOthers => widget.apiService.isPersonnelHead || widget.apiService.isAdmin;

  /// เห็นครูทุกคน: หัวหน้างานบุคคล ผู้ดูแลระบบ และผู้อำนวยการ (ดูได้อย่างเดียว)
  bool get _seeAll => _canEditOthers || widget.apiService.isDirector;

  @override
  void initState() {
    super.initState();
    _loadGrid();
    _loadMyLeaves();
    if (_seeAll) {
      _loadAllTeachers();
      _loadAllLeaves();
      _loadPeriodSummary();
    }
  }

  Future<void> _loadMyLeaves() async {
    setState(() {
      _isLoading = true;
      _errorMessage = null;
    });
    try {
      final leaves = await widget.apiService.getMyLeaves();
      if (mounted) {
        setState(() {
          _myLeaves = leaves;
          _isLoading = false;
        });
      }
    } catch (e) {
      if (mounted) {
        setState(() {
          _errorMessage = e.toString().replaceFirst('Exception: ', '');
          _isLoading = false;
        });
      }
    }
  }

  Future<void> _loadAllTeachers() async {
    try {
      final summary = await widget.apiService.getLeavesSummaryByTeacher();
      if (mounted) {
        setState(() {
          _allTeachers = summary;
        });
      }
    } catch (_) {}
  }

  Future<void> _loadAllLeaves() async {
    setState(() => _isLoadingAllLeaves = true);
    try {
      final leaves = await widget.apiService.getAllLeaves();
      if (mounted) {
        setState(() {
          _allLeaves = leaves;
          _isLoadingAllLeaves = false;
        });
      }
    } catch (_) {
      if (mounted) {
        setState(() => _isLoadingAllLeaves = false);
      }
    }
  }

  Future<void> _deleteLeave(int id, String type) async {
    final confirm = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('ยืนยันการยกเลิก'),
        content: Text('คุณต้องการยกเลิกคำขอ$typeนี้ใช่หรือไม่?'),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('ไม่ยกเลิก'),
          ),
          FilledButton(
            style: FilledButton.styleFrom(backgroundColor: const Color(0xFFB91C1C)),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('ยืนยันยกเลิก'),
          ),
        ],
      ),
    );

    if (confirm != true) return;

    try {
      await widget.apiService.deleteLeave(id);
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            backgroundColor: Color(0xFF15803D),
            content: Text('ยกเลิกคำขอเรียบร้อยแล้ว'),
          ),
        );
        _reloadAll();
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            backgroundColor: Colors.red.shade700,
            content: Text('ยกเลิกไม่สำเร็จ: $e'),
          ),
        );
      }
    }
  }

  Future<void> _printSingleLeaveForm(int leaveId) async {
    final url = '${widget.apiService.baseUrl}/api/v1/leaves/$leaveId/form-print';
    final uri = Uri.parse(url);
    try {
      final launched = await launchUrl(uri, mode: LaunchMode.externalApplication);
      if (!launched) {
        await launchUrl(uri, mode: LaunchMode.platformDefault);
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            backgroundColor: Colors.red.shade700,
            content: Text('ไม่สามารถเปิดหน้าพิมพ์ใบลาได้: $e'),
          ),
        );
      }
    }
  }

  Future<void> _loadPeriodSummary() async {
    setState(() {
      _loadingPeriodSummary = true;
      _periodSummaryError = null;
    });
    try {
      final data = await widget.apiService.getPeriodLeaveSummary(
        mode: _reportMode,
        term: _reportTerm,
        year: _reportYear,
        month: _reportMonth,
        teacherCode: _selectedFilterTeacherCode,
      );
      if (mounted) {
        setState(() {
          _periodSummary = data;
          _reportTerm = data['term']?.toString() ?? _reportTerm;
          _reportYear = data['year']?.toString() ?? _reportYear;
          _reportMonth = data['month']?.toString() ?? _reportMonth;
          _loadingPeriodSummary = false;
        });
      }
    } catch (e) {
      if (mounted) {
        setState(() {
          _periodSummaryError = e.toString().replaceFirst('Exception: ', '');
          _loadingPeriodSummary = false;
        });
      }
    }
  }

  Future<void> _printLeaveReport() async {
    final q = <String, String>{
      'mode': _reportMode,
      'teacher_code': _selectedFilterTeacherCode,
    };
    if (_reportTerm != null && _reportTerm!.isNotEmpty) q['term'] = _reportTerm!;
    if (_reportYear != null && _reportYear!.isNotEmpty) q['year'] = _reportYear!;
    if (_reportMonth != null && _reportMonth!.isNotEmpty) q['month'] = _reportMonth!;
    final uri = Uri.parse('${widget.apiService.baseUrl}/api/v1/leaves/report-print').replace(queryParameters: q);
    try {
      final launched = await launchUrl(uri, mode: LaunchMode.externalApplication);
      if (!launched) {
        await launchUrl(uri, mode: LaunchMode.platformDefault);
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            backgroundColor: Colors.red.shade700,
            content: Text('ไม่สามารถเปิดหน้าพิมพ์รายงานได้: $e'),
          ),
        );
      }
    }
  }

  /// เปิดแบบฟอร์มใบลาราชการ (หรือแบบขอเข้าสาย) ในป๊อปอัพขนาดเต็ม: ใช้ทั้งบันทึกใหม่จากตารางและแก้ไขรายการเดิม
  Future<bool> _showLeaveFormDialog(Map<String, dynamic> item, {bool create = false, List<String>? types}) async {
    bool saved = false;
    final onlyLate = types != null && types.length == 1 && types.first == 'ขอเข้าสาย';
    final isLateRecord = !create && item['leave_type']?.toString() == 'ขอเข้าสาย';

    await showDialog(
      context: context,
      builder: (dialogCtx) {
        return Dialog(
          backgroundColor: const Color(0xFFF8FAFC),
          insetPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 20),
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 960),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 14),
                  decoration: const BoxDecoration(
                    color: Colors.white,
                    borderRadius: BorderRadius.vertical(top: Radius.circular(16)),
                    border: Border(bottom: BorderSide(color: Color(0xFFE2E8F0))),
                  ),
                  child: Row(
                    children: [
                      const Icon(Icons.description_outlined, color: Color(0xFF15803D), size: 22),
                      const SizedBox(width: 10),
                      Expanded(
                        child: Text(
                          create
                              ? (onlyLate ? 'แจ้งขอเข้าสาย (ขส)' : 'แบบฟอร์มใบลาป่วย ลากิจส่วนตัว ลาคลอด และลาอุปสมบท')
                              : 'แก้ไขข้อมูลการลา: ${item['teacher_name'] ?? ''}',
                          style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w800, color: Color(0xFF0F172A)),
                        ),
                      ),
                      IconButton(
                        tooltip: 'ปิดหน้าต่าง',
                        onPressed: () => Navigator.of(dialogCtx).pop(),
                        icon: const Icon(Icons.close_rounded),
                      ),
                    ],
                  ),
                ),
                Flexible(
                  child: SingleChildScrollView(
                    padding: const EdgeInsets.all(20),
                    child: OfficialLeaveForm(
                      apiService: widget.apiService,
                      initialItem: item,
                      isEdit: !create,
                      initialMode: (onlyLate || isLateRecord) ? 'late' : 'leave',
                      allowModeSwitch: !onlyLate,
                      onCancel: () => Navigator.of(dialogCtx).pop(),
                      onSaved: () {
                        saved = true;
                        Navigator.of(dialogCtx).pop();
                        _reloadAll();
                      },
                    ),
                  ),
                ),
              ],
            ),
          ),
        );
      },
    );
    return saved;
  }

  Color _getTypeColor(String type) {
    switch (type) {
      case 'ลากิจ':
      case 'ลากิจส่วนตัว':
        return const Color(0xFFD97706); // Amber
      case 'ลาป่วย':
        return const Color(0xFF059669); // Emerald
      case 'ลาคลอด':
        return const Color(0xFFDB2777); // Rose/Pink
      case 'ลาอุปสมบท':
        return const Color(0xFFB45309); // Ochre/Saffron
      case 'ขอเข้าสาย':
        return const Color(0xFF2563EB); // Royal Blue
      default:
        return Colors.grey.shade700;
    }
  }

  IconData _getTypeIcon(String type) {
    switch (type) {
      case 'ลากิจ':
      case 'ลากิจส่วนตัว':
        return Icons.business_center_rounded;
      case 'ลาป่วย':
        return Icons.healing_rounded;
      case 'ลาคลอด':
        return Icons.child_friendly_rounded;
      case 'ลาอุปสมบท':
        return Icons.temple_buddhist_rounded;
      case 'ขอเข้าสาย':
        return Icons.access_time_filled_rounded;
      default:
        return Icons.event_note_rounded;
    }
  }

  String _formatThaiDate(String? dateStr) {
    if (dateStr == null || dateStr.isEmpty) return '-';
    try {
      final d = DateTime.parse(dateStr);
      final thaiMonths = [
        '', 'ม.ค.', 'ก.พ.', 'มี.ค.', 'เม.ย.', 'พ.ค.', 'มิ.ย.',
        'ก.ค.', 'ส.ค.', 'ก.ย.', 'ต.ค.', 'พ.ย.', 'ธ.ค.'
      ];
      final thaiYear = d.year + 543;
      return '${d.day} ${thaiMonths[d.month]} $thaiYear';
    } catch (_) {
      return dateStr;
    }
  }

  @override
  Widget build(BuildContext context) {
    final user = widget.apiService.currentUser;
    final isPersonnelHead = _canEditOthers;
    final isDirector = widget.apiService.isDirector && !_canEditOthers;
    final narrow = MediaQuery.of(context).size.width < 700;

    return ValueListenableBuilder<SchoolThemeConfig>(
      valueListenable: widget.apiService.themeNotifier,
      builder: (context, theme, _) {
        final primaryColor = theme.primaryColor;

        return Scaffold(
          backgroundColor: const Color(0xFFF8FAFC),
          body: Column(
            children: [
              // 1. PAGE HEADER
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 16),
                decoration: BoxDecoration(
                  color: Colors.white,
                  border: Border(bottom: BorderSide(color: Colors.grey.shade200)),
                  boxShadow: [
                    BoxShadow(
                      color: Colors.black.withValues(alpha: 0.02),
                      blurRadius: 4,
                      offset: const Offset(0, 2),
                    ),
                  ],
                ),
                child: Row(
                  children: [
                    Container(
                      width: 44,
                      height: 44,
                      decoration: BoxDecoration(
                        color: isPersonnelHead ? const Color(0xFF16A34A).withValues(alpha: 0.12) : primaryColor.withValues(alpha: 0.1),
                        borderRadius: BorderRadius.circular(12),
                      ),
                      child: Icon(
                        isPersonnelHead ? Icons.manage_accounts_rounded : Icons.calendar_month_rounded,
                        color: isPersonnelHead ? const Color(0xFF16A34A) : primaryColor,
                        size: 24,
                      ),
                    ),
                    const SizedBox(width: 14),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Row(
                            children: [
                              Text(
                                'ลงเวลาครู & บันทึกการลา',
                                style: const TextStyle(
                                  fontSize: 18,
                                  fontWeight: FontWeight.bold,
                                  color: Color(0xFF0F172A),
                                ),
                              ),
                              if (isPersonnelHead) ...[
                                const SizedBox(width: 8),
                                Container(
                                  padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                                  decoration: BoxDecoration(
                                    color: const Color(0xFFDCFCE7),
                                    borderRadius: BorderRadius.circular(6),
                                    border: Border.all(color: const Color(0xFF16A34A)),
                                  ),
                                  child: const Text(
                                    'หัวหน้าบุคคล',
                                    style: TextStyle(
                                      fontSize: 11,
                                      fontWeight: FontWeight.bold,
                                      color: Color(0xFF15803D),
                                    ),
                                  ),
                                ),
                              ],
                            ],
                          ),
                          Text(
                            isPersonnelHead
                                ? 'ผู้ใช้งาน: ${user?.name ?? "หัวหน้าบุคคล"} (สิทธิ์หัวหน้าบุคคล: สามารถบันทึกแทนครูทุกคนและพิมพ์รายงานได้)'
                                : isDirector
                                    ? 'ผู้อำนวยการ: ดูภาพรวมการมาของครูและรายบุคคลได้ (แก้ไขไม่ได้)'
                                    : 'ตารางลงเวลา การลากิจ ลาป่วย และการขอเข้าสายของครู',
                            style: TextStyle(fontSize: 12, color: Colors.grey.shade600),
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
              ),

              // 2. PRIMARY BUTTONS TOGGLE
              Container(
                color: Colors.white,
                padding: EdgeInsets.symmetric(horizontal: narrow ? 10 : 24, vertical: 12),
                child: LayoutBuilder(
                  builder: (ctx, c) {
                    final buttons = <Widget>[
                      _buildTopNavButton(
                        index: 0,
                        icon: Icons.fact_check_rounded,
                        label: 'ตารางลงเวลาครู',
                        sublabel: _seeAll ? 'ภาพรวมการมาของครูทุกคนและรายบุคคล' : 'มา สาย ลา ของฉัน • แตะวันเพื่อขอลา/ขอเข้าสาย',
                        primaryColor: primaryColor,
                      ),
                      if (!isDirector)
                        _buildTopNavButton(
                          index: 3,
                          icon: Icons.description_rounded,
                          label: isPersonnelHead ? 'เขียนใบลา (ตนเอง/แทนครู)' : 'เขียนใบลา / ขอเข้าสาย',
                          sublabel: 'กรอกแบบฟอร์มใบลาราชการ • คำนวณตารางอัตโนมัติ',
                          primaryColor: const Color(0xFF047857),
                        ),
                      if (!isDirector)
                        _buildTopNavButton(
                          index: 1,
                          icon: Icons.query_stats_rounded,
                          label: 'สถิติวันลาของฉัน',
                          sublabel: 'สถิติวันลาสะสมและประวัติส่วนตัว',
                          primaryColor: primaryColor,
                        ),
                      if (_seeAll)
                        _buildTopNavButton(
                          index: 2,
                          icon: Icons.manage_accounts_rounded,
                          label: isPersonnelHead ? 'จัดการรายการลา & พิมพ์รายงาน' : 'รายการลา & พิมพ์รายงาน',
                          sublabel: isPersonnelHead ? 'แก้ไขคำขอลาแทนครู และพิมพ์รายงานสรุป' : 'ดูรายการลาของครูทุกคน และพิมพ์รายงาน',
                          primaryColor: const Color(0xFF15803D),
                        ),
                    ];
                    if (c.maxWidth < 920 && buttons.length > 2) {
                      final colW = (c.maxWidth - 10) / 2;
                      return Wrap(
                        spacing: 10,
                        runSpacing: 10,
                        children: [for (final b in buttons) SizedBox(width: colW - 0.01, child: b)],
                      );
                    }
                    return Row(
                      children: [
                        for (var i = 0; i < buttons.length; i++) ...[
                          if (i > 0) SizedBox(width: narrow ? 8 : 12),
                          Expanded(child: buttons[i]),
                        ],
                      ],
                    );
                  },
                ),
              ),
              const Divider(height: 1, thickness: 1, color: Color(0xFFE2E8F0)),

              // 3. MAIN BODY
              Expanded(
                child: _currentView == 0
                    ? _buildAttendanceGridView(primaryColor)
                    : _currentView == 3
                        ? _buildWriteLeaveFormView()
                        : _isLoading
                            ? const Center(child: CircularProgressIndicator())
                            : _errorMessage != null
                                ? Center(
                                    child: Padding(
                                      padding: const EdgeInsets.all(24),
                                      child: Column(
                                        mainAxisSize: MainAxisSize.min,
                                        children: [
                                          Icon(Icons.error_outline_rounded, size: 48, color: Colors.red.shade400),
                                          const SizedBox(height: 12),
                                          Text(_errorMessage!, style: const TextStyle(fontSize: 16)),
                                          const SizedBox(height: 16),
                                          FilledButton(onPressed: _loadMyLeaves, child: const Text('ลองใหม่')),
                                        ],
                                      ),
                                    ),
                                  )
                                : _currentView == 1
                                    ? _buildStatsAndHistoryView(primaryColor)
                                    : _buildPersonnelHeadManagementView(primaryColor),
              ),
            ],
          ),
        );
      },
    );
  }

  // -------------------------------------------------------------
  // VIEW 0: ตารางลงเวลาครู (/ มา อัตโนมัติ 06:00, ส, ขส, ล, ร)
  // -------------------------------------------------------------
  Future<void> _loadGrid() async {
    setState(() {
      _gridLoading = true;
      _gridError = null;
    });
    try {
      var sem = widget.apiService.defaultSemesterNotifier.value;
      if (sem == null) {
        await widget.apiService.getSemesterConfigs();
        sem = widget.apiService.defaultSemesterNotifier.value;
      }
      if (sem == null) throw Exception('ยังไม่ได้ตั้งค่าภาคเรียน');
      final data = await widget.apiService.getTeacherAttendanceGrid(term: sem.term, year: sem.year);
      if (mounted) {
        setState(() {
          _grid = data;
          _gridLoading = false;
        });
      }
    } catch (e) {
      if (mounted) {
        setState(() {
          _gridError = e.toString().replaceFirst('Exception: ', '');
          _gridLoading = false;
        });
      }
    }
  }

  /// หลังบันทึก / แก้ไข / ลบ: โหลดทุกส่วนที่ใช้ข้อมูลการลาใหม่
  void _reloadAll() {
    _loadMyLeaves();
    if (_seeAll) {
      _loadAllLeaves();
      _loadPeriodSummary();
    }
    _loadGrid();
  }

  void _toast(String text, {bool ok = true}) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(
      content: Text(text),
      backgroundColor: ok ? const Color(0xFF15803D) : const Color(0xFFB91C1C),
    ));
  }

  Future<void> _setMark(Map<String, dynamic> row, String date, String status) async {
    final g = _grid;
    if (g == null) return;
    try {
      await widget.apiService.setTeacherAttendanceMark(
        term: g['term'].toString(),
        year: g['year'].toString(),
        teacherCode: row['teacher_code'].toString(),
        date: date,
        status: status,
      );
      _toast(status.isEmpty
          ? 'บันทึก ${row['teacher_name']} วันที่ ${thaiShortDate(date)} เป็น มา แล้ว'
          : 'บันทึก ${row['teacher_name']} วันที่ ${thaiShortDate(date)} เป็น ${TeacherMark.label[status]} ($status) แล้ว');
      await _loadGrid();
    } catch (e) {
      _toast('บันทึกไม่สำเร็จ: ${e.toString().replaceFirst('Exception: ', '')}', ok: false);
    }
  }

  /// รายการลาเต็ม (มีเหตุผล เบอร์โทร) จากรายการที่โหลดไว้; ไม่เจอให้โหลดใหม่หนึ่งครั้ง
  Future<Map<String, dynamic>?> _leaveFull(dynamic id) async {
    Map<String, dynamic>? find() {
      for (final l in [..._allLeaves, ..._myLeaves]) {
        if (l['id'] == id) return l;
      }
      return null;
    }

    final hit = find();
    if (hit != null) return hit;
    await _loadMyLeaves();
    if (_seeAll) await _loadAllLeaves();
    return find();
  }

  /// เปิดแบบฟอร์มใบลาราชการ (ป๊อปอัพ) เพื่อบันทึก ขส หรือ ล ของครูในแถวนั้น เริ่มที่วันที่แตะ
  Future<void> _requestFromGrid(Map<String, dynamic> row, String date, String symbol) async {
    await _showLeaveFormDialog({
      'teacher_code': row['teacher_code'],
      'teacher_name': row['teacher_name'],
      'leave_type': symbol == 'ขส' ? 'ขอเข้าสาย' : 'ลาป่วย',
      'start_date': date,
      'end_date': date,
    }, create: true, types: symbol == 'ขส' ? const ['ขอเข้าสาย'] : const ['ลาป่วย', 'ลากิจ', 'ลาคลอด', 'ลาอุปสมบท']);
  }

  Future<void> _editFromGrid(dynamic leaveId) async {
    final full = await _leaveFull(leaveId);
    if (full == null) {
      _toast('ไม่พบรายการลานี้ กรุณารีเฟรช', ok: false);
      return;
    }
    await _showLeaveFormDialog(full);
  }

  Future<void> _onGridCellTap(Map<String, dynamic> row, int slot) async {
    final g = _grid;
    if (g == null) return;
    final dates = (g['dates'] as List).map((e) => e.toString()).toList();
    final date = dates[slot];
    final isFuture = date.compareTo(g['today']?.toString() ?? '') > 0;
    final status = ((row['status_list'] as List)[slot] ?? '').toString();
    final infoRaw = (row['info'] as List)[slot];
    final info = infoRaw is Map ? Map<String, dynamic>.from(infoRaw) : null;
    final canEdit = g['can_edit'] == true;
    final isMine = row['teacher_code'].toString() == (g['my_code'] ?? '').toString();
    final full = info == null ? null : await _leaveFull(info['leave_id']);
    if (!mounted) return;

    await showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.white,
      shape: const RoundedRectangleBorder(borderRadius: BorderRadius.vertical(top: Radius.circular(16))),
      builder: (sheetCtx) {
        void run(VoidCallback action) {
          Navigator.of(sheetCtx).pop();
          action();
        }

        Widget option(String sym, String title, String subtitle, VoidCallback? onTap) {
          final current = status == sym;
          return ListTile(
            enabled: onTap != null || current,
            leading: CircleAvatar(
              radius: 18,
              backgroundColor: sym == '/' ? const Color(0xFFDCFCE7) : TeacherMark.fill(sym),
              child: Text(sym,
                  style: TextStyle(fontWeight: FontWeight.bold, color: TeacherMark.color(sym), fontSize: sym.length > 1 ? 13 : 16)),
            ),
            title: Text(title, style: TextStyle(fontWeight: current ? FontWeight.bold : FontWeight.w600)),
            subtitle: Text(subtitle, style: const TextStyle(fontSize: 12)),
            trailing: current ? Icon(Icons.check_circle_rounded, color: TeacherMark.color(sym)) : null,
            onTap: onTap == null ? null : () => run(onTap),
          );
        }

        Widget note(String text, {Color color = const Color(0xFF475569)}) => Padding(
              padding: const EdgeInsets.fromLTRB(20, 4, 20, 12),
              child: Text(text, style: TextStyle(fontSize: 13, color: color)),
            );

        final children = <Widget>[];
        if (info != null) {
          final type = info['leave_type']?.toString() ?? '';
          final start = info['start_date']?.toString() ?? date;
          final end = info['end_date']?.toString() ?? start;
          final time = info['time']?.toString() ?? '';
          final reason = (full?['reason'] ?? '').toString();
          final phone = (full?['contact_phone'] ?? full?['phone'] ?? '').toString();
          final approval = info['approval']?.toString() ?? 'pending';
          children.add(Container(
            margin: const EdgeInsets.fromLTRB(16, 4, 16, 8),
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(
              color: TeacherMark.fill(status),
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: TeacherMark.color(status).withValues(alpha: 0.35)),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(children: [
                  Text(type, style: TextStyle(fontWeight: FontWeight.bold, fontSize: 15, color: TeacherMark.color(status))),
                  const SizedBox(width: 8),
                  _buildStatusBadge(approval),
                ]),
                const SizedBox(height: 6),
                Text(start == end ? 'วันที่ ${thaiShortDate(start)}' : 'วันที่ ${thaiShortDate(start)} ถึง ${thaiShortDate(end)}',
                    style: const TextStyle(fontSize: 13)),
                if (time.isNotEmpty) Text('เวลาที่คาดว่าจะมาถึง $time น.', style: const TextStyle(fontSize: 13)),
                if (reason.isNotEmpty) Text('เหตุผล: $reason', style: const TextStyle(fontSize: 13)),
                if (phone.isNotEmpty) Text('เบอร์ติดต่อ: $phone', style: const TextStyle(fontSize: 13)),
              ],
            ),
          ));
          if (canEdit || isMine) {
            children.add(Padding(
              padding: const EdgeInsets.fromLTRB(16, 0, 16, 4),
              child: Wrap(spacing: 10, runSpacing: 8, children: [
                OutlinedButton.icon(
                  icon: const Icon(Icons.edit_note_rounded, size: 18),
                  label: const Text('แก้ไขรายการนี้'),
                  onPressed: () => run(() => _editFromGrid(info['leave_id'])),
                ),
                OutlinedButton.icon(
                  style: OutlinedButton.styleFrom(foregroundColor: const Color(0xFFB91C1C)),
                  icon: const Icon(Icons.delete_outline_rounded, size: 18),
                  label: Text(canEdit ? 'ลบรายการนี้' : 'ยกเลิกคำขอ'),
                  onPressed: () => run(() => _deleteLeave(info['leave_id'] as int, type)),
                ),
              ]),
            ));
            if (start != end) children.add(note('รายการนี้ครอบคลุมหลายวัน การลบจะลบทั้งรายการ ถ้าจะเปลี่ยนบางวันให้กด "แก้ไขรายการนี้" แล้วเลื่อนวันที่'));
          }
        } else if (canEdit) {
          children.addAll([
            option('/', 'มา', 'มาตรงเวลา (ระบบลงให้อัตโนมัติทุกวันเรียนตั้งแต่ ${g['day_starts'] ?? '06:00'} น.)',
                status == 'ส' || status == 'ร' ? () => _setMark(row, date, '') : null),
            option('ส', 'มาสาย', isFuture ? 'ลงได้เฉพาะวันนี้หรือวันที่ผ่านมาแล้ว' : 'มาไม่ทันลงเวลา (ไม่ต้องกรอกรายละเอียด)',
                isFuture || status == 'ส' ? null : () => _setMark(row, date, 'ส')),
            option('ขส', 'ขอเข้าสาย', 'กรอกเวลาที่จะมาถึงและเหตุผล', () => _requestFromGrid(row, date, 'ขส')),
            option('ล', 'ลา (ป่วย / กิจส่วนตัว / คลอด / อุปสมบท)', 'เปิดแบบฟอร์มใบลาราชการ พร้อมคำนวณสถิติอัตโนมัติ', () => _requestFromGrid(row, date, 'ล')),
            option('ร', 'ไปราชการ', 'ไม่ต้องกรอกรายละเอียด', status == 'ร' ? null : () => _setMark(row, date, 'ร')),
          ]);
        } else if (isMine) {
          if (status == 'ส' || status == 'ร') {
            children.add(note('หัวหน้างานบุคคลบันทึกวันนี้เป็น ${TeacherMark.label[status]} ($status) หากไม่ถูกต้องกรุณาติดต่อหัวหน้างานบุคคล'));
          } else {
            children.addAll([
              option('ขส', 'ขอเข้าสาย', 'กรอกเวลาที่จะมาถึงและเหตุผล', () => _requestFromGrid(row, date, 'ขส')),
              option('ล', 'ลา (ป่วย / กิจส่วนตัว / คลอด / อุปสมบท)', 'เปิดแบบฟอร์มใบลาราชการ พร้อมคำนวณสถิติอัตโนมัติ', () => _requestFromGrid(row, date, 'ล')),
            ]);
          }
        } else {
          children.add(note(status.isEmpty ? 'ยังไม่ถึงวันนี้' : 'สถานะ: ${TeacherMark.label[status] ?? status} (ดูได้อย่างเดียว)'));
        }

        return SafeArea(
          child: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(20, 16, 20, 8),
                  child: Row(children: [
                    Expanded(
                      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                        Text('${row['teacher_name']}', style: const TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
                        Text('วัน${dayFullThai[slot % 5]}ที่ ${thaiShortDate(date)}${isFuture ? ' (ล่วงหน้า)' : ''}',
                            style: const TextStyle(fontSize: 13, color: Color(0xFF64748B))),
                      ]),
                    ),
                    if (status.isNotEmpty)
                      Container(
                        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                        decoration: BoxDecoration(
                          color: status == '/' ? const Color(0xFFDCFCE7) : TeacherMark.fill(status),
                          borderRadius: BorderRadius.circular(20),
                        ),
                        child: Text('$status ${TeacherMark.label[status] ?? ''}',
                            style: TextStyle(fontWeight: FontWeight.bold, color: TeacherMark.color(status))),
                      ),
                  ]),
                ),
                const Divider(height: 1),
                const SizedBox(height: 6),
                ...children,
                const SizedBox(height: 10),
              ],
            ),
          ),
        );
      },
    );
  }

  /// สรุปของครูหนึ่งคน: มา (รวม ส ขส ร) • ส • ขส • ล • ร  นับเฉพาะวันเรียนที่ผ่านมาแล้ว
  Widget _summaryChips(Map<String, dynamic> s) {
    Widget chip(String label, String value, Color color, {String? sub}) => Container(
          constraints: const BoxConstraints(minWidth: 120),
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
          decoration: BoxDecoration(
            color: Colors.white,
            borderRadius: BorderRadius.circular(12),
            border: Border(left: BorderSide(color: color, width: 4), top: const BorderSide(color: Color(0xFFE2E8F0)),
                right: const BorderSide(color: Color(0xFFE2E8F0)), bottom: const BorderSide(color: Color(0xFFE2E8F0))),
          ),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
            Text(label, style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: Color(0xFF475569))),
            Text(value, style: const TextStyle(fontSize: 20, fontWeight: FontWeight.w900, color: Color(0xFF0F172A))),
            if (sub != null) Text(sub, style: const TextStyle(fontSize: 11, color: Color(0xFF64748B))),
          ]),
        );
    int n(String k) => (s[k] as num?)?.toInt() ?? 0;
    return Wrap(spacing: 10, runSpacing: 10, children: [
      chip('วันเรียนถึงวันนี้', '${n('school_days')} วัน', const Color(0xFF94A3B8)),
      chip('มา (/)', '${n('present')} วัน', TeacherMark.color('/'), sub: 'ตรงเวลา ${n('on_time')} วัน'),
      chip('มาสาย (ส)', '${n('late')} ครั้ง', TeacherMark.color('ส')),
      chip('ขอเข้าสาย (ขส)', '${n('late_request')} ครั้ง', TeacherMark.color('ขส')),
      chip('ลาป่วย', '${n('leave_puay_times')} ครั้ง', const Color(0xFF059669), sub: 'รวม ${n('leave_puay')} วัน'),
      chip('ลากิจส่วนตัว', '${n('leave_kij_times')} ครั้ง', const Color(0xFFD97706), sub: 'รวม ${n('leave_kij')} วัน'),
      chip(
        'รวมการลา (ล)',
        '${n('leave_times')} ครั้ง',
        TeacherMark.color('ล'),
        sub: 'รวมทั้งสิ้น ${n('leave')} วัน (ตามใบลา)',
      ),
      chip('ไปราชการ (ร)', '${n('official')} วัน', TeacherMark.color('ร')),
    ]);
  }

  /// รายบุคคล: สรุป + ทุกวันที่ไม่ใช่ "มา" ตามปกติ (รวมวันลาต่อเนื่องของใบลาเดียวกันเป็น 1 ครั้ง)
  Future<void> _showTeacherDetail(Map<String, dynamic> row) async {
    final g = _grid;
    if (g == null) return;
    final dates = (g['dates'] as List).map((e) => e.toString()).toList();
    final status = (row['status_list'] as List).map((e) => (e ?? '').toString()).toList();
    final info = row['info'] as List;
    final today = g['today']?.toString() ?? '';
    final code = row['teacher_code'].toString();
    if (_seeAll && _allLeaves.isEmpty) await _loadAllLeaves();
    if (!mounted) return;
    final grouped = <Map<String, dynamic>>[];
    for (var i = 0; i < dates.length && i < status.length; i++) {
      final st = status[i];
      if (st.isEmpty || st == '/') continue;
      final inf = info[i] is Map ? Map<String, dynamic>.from(info[i] as Map) : null;
      final key = inf != null ? 'L${inf['leave_id']}' : 'M$i';
      if (grouped.isNotEmpty && grouped.last['key'] == key) {
        grouped.last['last'] = i;
        grouped.last['days'] = (grouped.last['days'] as int) + 1;
        continue;
      }
      grouped.add({'key': key, 'st': st, 'first': i, 'last': i, 'days': 1, 'inf': inf});
    }
    final events = <Widget>[];
    for (final gItem in grouped) {
      final st = gItem['st'] as String;
      final first = gItem['first'] as int;
      final last = gItem['last'] as int;
      final days = gItem['days'] as int;
      final inf = gItem['inf'] as Map<String, dynamic>?;
      Map<String, dynamic>? full;
      for (final l in [..._allLeaves, ..._myLeaves]) {
        if (inf != null && l['id'] == inf['leave_id']) full = l;
      }
      final typeLabel = inf != null ? inf['leave_type'].toString() : (TeacherMark.label[st] ?? st);
      final parts = <String>[
        if (st == 'ล') '$typeLabel • 1 ครั้ง (รวม $days วัน)' else typeLabel,
        if (inf != null && (inf['time'] ?? '').toString().isNotEmpty) 'ถึง ${inf['time']} น.',
        if ((full?['reason'] ?? '').toString().isNotEmpty) full!['reason'].toString(),
      ];
      final dateHeading = first == last
          ? 'วัน${dayFullThai[first % 5]}ที่ ${thaiShortDate(dates[first])}${dates[first].compareTo(today) > 0 ? ' (ล่วงหน้า)' : ''}'
          : 'วัน${dayFullThai[first % 5]}ที่ ${thaiShortDate(dates[first])} – วัน${dayFullThai[last % 5]}ที่ ${thaiShortDate(dates[last])}${dates[first].compareTo(today) > 0 ? ' (ล่วงหน้า)' : ''}';
      events.add(ListTile(
        dense: true,
        contentPadding: EdgeInsets.zero,
        leading: CircleAvatar(
          radius: 15,
          backgroundColor: TeacherMark.fill(st),
          child: Text(st, style: TextStyle(fontSize: st.length > 1 ? 11 : 14, fontWeight: FontWeight.bold, color: TeacherMark.color(st))),
        ),
        title: Text(dateHeading, style: const TextStyle(fontWeight: FontWeight.w600)),
        subtitle: Text(parts.join(' • ')),
      ));
    }
    await showDialog(
      context: context,
      builder: (ctx) => AlertDialog(
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
        title: Text('${row['teacher_name']}', style: const TextStyle(fontSize: 17, fontWeight: FontWeight.bold)),
        content: SizedBox(
          width: 640,
          child: SingleChildScrollView(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
              Text('ภาคเรียนที่ ${g['term']}/${g['year']} • รหัสครู $code',
                  style: const TextStyle(fontSize: 13, color: Color(0xFF64748B))),
              const SizedBox(height: 12),
              _summaryChips(Map<String, dynamic>.from((row['summary'] as Map?) ?? const {})),
              const SizedBox(height: 16),
              const Text('วันที่ไม่ได้มาตรงเวลาตามปกติ', style: TextStyle(fontWeight: FontWeight.bold)),
              const SizedBox(height: 4),
              if (events.isEmpty)
                const Padding(
                  padding: EdgeInsets.symmetric(vertical: 8),
                  child: Text('มาตรงเวลาทุกวัน', style: TextStyle(color: Color(0xFF15803D))),
                )
              else
                ...events,
            ]),
          ),
        ),
        actions: [
          if (_seeAll)
            TextButton(
              onPressed: () {
                Navigator.pop(ctx);
                setState(() {
                  _selectedFilterTeacherCode = _allTeachers.any((t) => t['teacher_code'] == code) ? code : 'all';
                  _reportMode = 'term';
                  _currentView = 2;
                });
                _loadPeriodSummary();
              },
              child: const Text('ดูสรุปการลารายบุคคลของครูคนนี้'),
            ),
          FilledButton(onPressed: () => Navigator.pop(ctx), child: const Text('ปิด')),
        ],
      ),
    );
  }

  /// ช่วงที่กำลังดู (ยังไม่ได้เลื่อน = ช่วงที่มีวันนี้)
  TeacherPeriod _currentPeriod(Map<String, dynamic> g) =>
      TeacherPeriod.of(g, _period, _periodIndex[_period] ?? TeacherPeriod.todayIndex(g, _period));

  void _setPeriod(String kind, [int? index]) => setState(() {
        _period = kind;
        if (index != null) _periodIndex[kind] = index;
      });

  /// พิมพ์สรุปของช่วงที่เลือก (หน้า HTML จากเซิร์ฟเวอร์ เหมือนรายงานการลาเดิม) — ผู้ดูแลระบบและหัวหน้างานบุคคล
  Future<void> _printPeriod(TeacherPeriod p) async {
    final g = _grid;
    if (g == null) return;
    String q(Object v) => Uri.encodeQueryComponent(v.toString());
    final url = '${widget.apiService.baseUrl}/api/v1/leaves/attendance-print?term=${q(g['term'])}&year=${q(g['year'])}'
        '&period=${p.kind}${p.kind == 'term' ? '' : '&index=${p.index}'}';
    final uri = Uri.parse(url);
    try {
      final launched = await launchUrl(uri, mode: LaunchMode.externalApplication);
      if (!launched) await launchUrl(uri, mode: LaunchMode.platformDefault);
    } catch (e) {
      _toast('ไม่สามารถเปิดหน้าพิมพ์สรุปได้: $e', ok: false);
    }
  }

  Widget _buildAttendanceGridView(Color primaryColor) {
    final narrow = MediaQuery.of(context).size.width < 600;
    if (_grid == null) {
      if (_gridError != null) {
        return Center(
          child: Padding(
            padding: const EdgeInsets.all(24),
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              Icon(Icons.error_outline_rounded, size: 48, color: Colors.red.shade400),
              const SizedBox(height: 12),
              Text(_gridError!, style: const TextStyle(fontSize: 16), textAlign: TextAlign.center),
              const SizedBox(height: 16),
              FilledButton(onPressed: _loadGrid, child: const Text('ลองใหม่')),
            ]),
          ),
        );
      }
      return const Center(child: CircularProgressIndicator());
    }
    final g = _grid!;
    final rows = ((g['teachers'] as List?) ?? const []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    final seeAll = g['see_all'] == true;
    final canEdit = g['can_edit'] == true;
    final todaySlot = g['today_slot'] as int?;
    final holidays = ((g['holidays'] as List?) ?? const []).map((e) => e as int).toSet();
    final isSchoolDay = todaySlot != null && !holidays.contains(todaySlot);
    final dayStarted = g['day_started'] == true;
    final today = g['today']?.toString() ?? '';
    final period = _currentPeriod(g);
    final todayIdx = TeacherPeriod.todayIndex(g, _period);
    final lastIdx = TeacherPeriod.count(g, _period) - 1;
    int n(Map<String, dynamic> s, String k) => (s[k] as num?)?.toInt() ?? 0;

    Widget card(Widget child, {EdgeInsets padding = const EdgeInsets.all(16)}) => Container(
          padding: padding,
          decoration: BoxDecoration(
            color: Colors.white,
            borderRadius: BorderRadius.circular(14),
            border: Border.all(color: const Color(0xFFE2E8F0)),
          ),
          child: child,
        );

    Widget legend(String sym, String text) => Row(mainAxisSize: MainAxisSize.min, children: [
          TeacherMarkBadge(sym, size: 12),
          const SizedBox(width: 5),
          Text(text, style: const TextStyle(fontSize: 12.5, color: Color(0xFF475569))),
        ]);
    Widget swatch(Color c, String text) => Row(mainAxisSize: MainAxisSize.min, children: [
          Container(
            width: 24,
            height: 20,
            decoration: BoxDecoration(color: c, border: Border.all(color: const Color(0xFFCBD5E1)), borderRadius: BorderRadius.circular(5)),
          ),
          const SizedBox(width: 5),
          Text(text, style: const TextStyle(fontSize: 12.5, color: Color(0xFF475569))),
        ]);

    // ---------- วันนี้ ----------
    Widget? todayBox;
    if (seeAll && todaySlot != null) {
      final exceptions = <Widget>[];
      var present = 0;
      if (isSchoolDay && dayStarted) {
        for (final r in rows) {
          final st = ((r['status_list'] as List)[todaySlot] ?? '').toString();
          if (st.isNotEmpty && st != 'ล') present++;
          if (st.isEmpty || st == '/') continue;
          final inf = (r['info'] as List)[todaySlot];
          final note = inf is Map
              ? '${inf['leave_type']}${(inf['time'] ?? '').toString().isNotEmpty ? ' ถึง ${inf['time']} น.' : ''}'
              : TeacherMark.label[st] ?? st;
          exceptions.add(InkWell(
            borderRadius: BorderRadius.circular(99),
            onTap: () => _onGridCellTap(r, todaySlot),
            child: Container(
              padding: const EdgeInsets.fromLTRB(4, 3, 12, 3),
              decoration: BoxDecoration(
                color: TeacherMark.fill(st),
                borderRadius: BorderRadius.circular(99),
                border: Border.all(color: TeacherMark.border(st)),
              ),
              child: Row(mainAxisSize: MainAxisSize.min, children: [
                TeacherMarkBadge(st, size: 12),
                const SizedBox(width: 8),
                Text('${r['teacher_name']}', style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600)),
                const SizedBox(width: 6),
                Text(note, style: const TextStyle(fontSize: 13, color: Color(0xFF475569))),
              ]),
            ),
          ));
        }
      }
      todayBox = card(
        Wrap(spacing: 14, runSpacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
          Row(mainAxisSize: MainAxisSize.min, children: [
            Container(width: 10, height: 10, decoration: const BoxDecoration(color: Color(0xFFF59E0B), shape: BoxShape.circle)),
            const SizedBox(width: 8),
            Text('วันนี้ วัน${dayFullThai[todaySlot % 5]}ที่ ${thaiShortDate(today)}',
                style: const TextStyle(fontSize: 15, fontWeight: FontWeight.bold, color: Color(0xFF0F172A))),
          ]),
          if (!isSchoolDay)
            const Text('เป็นวันหยุด', style: TextStyle(fontSize: 14, color: Color(0xFF64748B)))
          else if (!dayStarted)
            Text('ระบบจะลง / (มา) ให้ทุกคนเวลา ${g['day_starts'] ?? '06:00'} น.', style: const TextStyle(fontSize: 14, color: Color(0xFF475569)))
          else ...[
            Text.rich(TextSpan(style: const TextStyle(fontSize: 14, color: Color(0xFF334155)), children: [
              const TextSpan(text: 'มาแล้ว '),
              TextSpan(text: '$present', style: const TextStyle(fontWeight: FontWeight.w800, color: Color(0xFF0F172A))),
              TextSpan(text: ' จาก ${rows.length} คน'),
            ])),
            if (exceptions.isEmpty)
              Text('มาครบทุกคน ไม่มีใครลาหรือสาย', style: TextStyle(fontSize: 13.5, color: TeacherMark.color('/'), fontWeight: FontWeight.w600))
            else
              ...exceptions,
          ],
        ]),
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
      );
    } else if (!seeAll && rows.isNotEmpty) {
      final me = rows.first;
      final st = todaySlot == null ? '' : ((me['status_list'] as List)[todaySlot] ?? '').toString();
      final inf = todaySlot == null ? null : (me['info'] as List)[todaySlot];
      final what = st.isEmpty ? '' : ' · ${inf is Map ? inf['leave_type'] : TeacherMark.label[st]}';
      final sub = todaySlot == null
          ? 'วันนี้ไม่อยู่ในภาคเรียนนี้'
          : !isSchoolDay
              ? 'วันนี้เป็นวันหยุด'
              : (dayStarted ? 'ระบบลง / ให้อัตโนมัติเวลา ${g['day_starts'] ?? '06:00'} น.' : 'ระบบจะลง / ให้เวลา ${g['day_starts'] ?? '06:00'} น.');
      todayBox = card(Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Row(children: [
          Container(
            width: 46,
            height: 46,
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: st.isEmpty ? const Color(0xFFF8FAFC) : TeacherMark.soft(st),
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: st.isEmpty ? const Color(0xFFE2E8F0) : TeacherMark.border(st)),
            ),
            child: Text(st.isEmpty ? '–' : st,
                style: TextStyle(fontSize: st.length > 1 ? 17 : 24, fontWeight: FontWeight.w800, color: TeacherMark.color(st))),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('วันนี้ ${thaiShortDate(today)}$what', style: const TextStyle(fontSize: 15.5, fontWeight: FontWeight.bold)),
              Text(sub, style: const TextStyle(fontSize: 12.5, color: Color(0xFF64748B))),
            ]),
          ),
        ]),
        const SizedBox(height: 12),
        Row(children: [
          Expanded(
            child: OutlinedButton(
              style: OutlinedButton.styleFrom(
                foregroundColor: TeacherMark.color('ขส'),
                backgroundColor: TeacherMark.fill('ขส'),
                side: BorderSide(color: TeacherMark.border('ขส')),
                minimumSize: const Size(0, 44),
              ),
              onPressed: () => _requestFromGrid(me, today, 'ขส'),
              child: const Text('ขอเข้าสาย (ขส)', style: TextStyle(fontWeight: FontWeight.bold)),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: OutlinedButton(
              style: OutlinedButton.styleFrom(
                foregroundColor: TeacherMark.color('ล'),
                backgroundColor: TeacherMark.fill('ล'),
                side: BorderSide(color: TeacherMark.border('ล')),
                minimumSize: const Size(0, 44),
              ),
              onPressed: () => _requestFromGrid(me, today, 'ล'),
              child: const Text('แจ้งลา (ล)', style: TextStyle(fontWeight: FontWeight.bold)),
            ),
          ),
        ]),
      ]));
    }

    // ---------- ตัวเลขสรุปของช่วง ----------
    List<PeriodTile> tiles;
    if (seeAll) {
      tiles = PeriodTile.forAll(rows, period);
    } else {
      final s = rows.isEmpty ? <String, dynamic>{} : period.summaryOf(rows.first);
      final ok = n(s, 'school_days') > 0;
      PeriodTile tc(String sym, String key, String unit, [String extra = '']) {
        final v = n(s, key);
        return PeriodTile(sym, TeacherMark.label[sym]!, ok ? '$v' : '–', ok ? unit : '',
            !ok ? 'ยังไม่ถึงช่วงนี้' : (v == 0 ? 'ไม่มีในช่วงนี้' : 'ในช่วงนี้$extra'));
      }

      final myLeaveDays = n(s, 'leave');
      final myLeaveTimes = n(s, 'leave_times');
      final myLeaveSub = !ok
          ? 'ยังไม่ถึงช่วงนี้'
          : (myLeaveDays == 0
              ? 'ไม่มีการลาในช่วงนี้'
              : 'ลาป่วย ${n(s, 'leave_puay_times')} ครั้ง (${n(s, 'leave_puay')} วัน) • ลากิจ ${n(s, 'leave_kij_times')} ครั้ง (${n(s, 'leave_kij')} วัน)');

      tiles = [
        PeriodTile('/', 'มาปฏิบัติงาน', ok ? '${n(s, 'present')}/${n(s, 'school_days')}' : '–', ok ? 'วัน' : '',
            ok ? 'ตรงเวลา ${n(s, 'on_time')} วัน' : 'ยังไม่ถึงช่วงนี้'),
        tc('ส', 'late', 'ครั้ง'),
        tc('ขส', 'late_request', 'ครั้ง'),
        PeriodTile(
          'ล',
          'ลา (ครั้ง / รวมวัน)',
          ok ? '$myLeaveTimes' : '–',
          ok ? 'ครั้ง (รวม $myLeaveDays วัน)' : '',
          myLeaveSub,
        ),
        tc('ร', 'official', 'วัน'),
      ];
    }

    // ---------- คำแนะนำ ----------
    String hint;
    if (_period == 'term') {
      hint = seeAll
          ? 'ช่องละ 1 เดือน แสดงเฉพาะ ส ขส ล ร ที่เกิดขึ้น (เครื่องหมายถูก = มาตรงเวลาทุกวัน) • แตะช่องเพื่อเปิดเดือนนั้น'
          : 'แตะเดือนเพื่อดูปฏิทินของเดือนนั้น';
    } else if (canEdit) {
      hint = '${_period == 'month' ? 'แตะแถบ "สัปดาห์ที่ …" เพื่อดูสัปดาห์นั้นแบบช่องใหญ่ • ' : ''}'
          'แตะช่องวันเพื่อลง ส ขส ล ร • แตะชื่อครูเพื่อดูรายบุคคล • แตะหัวยอดรวมด้านขวาเพื่อเรียงคนที่มากที่สุดขึ้นก่อน';
    } else if (seeAll) {
      hint = 'ผู้อำนวยการดูได้อย่างเดียว • แตะชื่อครูเพื่อดูรายบุคคล แตะช่องวันเพื่อดูรายละเอียด • แตะหัวยอดรวมเพื่อเรียง';
    } else {
      hint = 'แตะวันเพื่อขอเข้าสาย (ขส) หรือลา (ล) • ส และ ร หัวหน้างานบุคคลเป็นผู้ลง';
    }

    final navButtonStyle = IconButton.styleFrom(
      side: const BorderSide(color: Color(0xFFE2E8F0)),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
    );
    final navigator = Row(mainAxisSize: MainAxisSize.min, children: [
      if (_period != 'term')
        IconButton(
          tooltip: 'ช่วงก่อนหน้า',
          style: navButtonStyle,
          onPressed: period.index <= 0 ? null : () => _setPeriod(_period, period.index - 1),
          icon: const Icon(Icons.chevron_left_rounded),
        ),
      ConstrainedBox(
        constraints: BoxConstraints(minWidth: narrow ? 180 : 250, maxWidth: narrow ? 240 : 380),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 6),
          child: Column(children: [
            Text(period.title, textAlign: TextAlign.center, style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w800, color: Color(0xFF0F172A))),
            Text(period.sub, textAlign: TextAlign.center, style: const TextStyle(fontSize: 12.5, color: Color(0xFF64748B))),
          ]),
        ),
      ),
      if (_period != 'term')
        IconButton(
          tooltip: 'ช่วงถัดไป',
          style: navButtonStyle,
          onPressed: period.index >= lastIdx ? null : () => _setPeriod(_period, period.index + 1),
          icon: const Icon(Icons.chevron_right_rounded),
        ),
    ]);

    final modeSwitch = SegmentedButton<String>(
      segments: [
        const ButtonSegment(value: 'week', label: Text('รายสัปดาห์')),
        const ButtonSegment(value: 'month', label: Text('รายเดือน')),
        ButtonSegment(value: 'term', label: Text(narrow ? 'ทั้งภาค' : 'ทั้งภาคเรียน')),
      ],
      selected: {_period},
      showSelectedIcon: false,
      onSelectionChanged: (v) => _setPeriod(v.first),
    );

    final mainCard = card(
      Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Row(children: [
          Icon(Icons.fact_check_rounded, color: primaryColor),
          const SizedBox(width: 8),
          Expanded(
            child: Text('ตารางลงเวลาครู · ภาคเรียนที่ ${g['term']}/${g['year']}',
                style: const TextStyle(fontSize: 16.5, fontWeight: FontWeight.bold, color: Color(0xFF0F172A))),
          ),
          if (seeAll && canEdit)
            narrow
                ? IconButton(tooltip: period.printLabel, onPressed: () => _printPeriod(period), icon: const Icon(Icons.print_rounded))
                : OutlinedButton.icon(
                    onPressed: () => _printPeriod(period),
                    icon: const Icon(Icons.print_rounded, size: 18),
                    label: Text(period.printLabel),
                  ),
          IconButton(
            tooltip: 'โหลดใหม่',
            onPressed: _gridLoading ? null : _loadGrid,
            icon: _gridLoading
                ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                : const Icon(Icons.refresh_rounded),
          ),
        ]),
        const SizedBox(height: 12),
        Wrap(
          spacing: 16,
          runSpacing: 10,
          alignment: WrapAlignment.spaceBetween,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            SingleChildScrollView(scrollDirection: Axis.horizontal, child: modeSwitch),
            navigator,
            if (_period != 'term' && period.index != todayIdx)
              TextButton.icon(
                onPressed: () => setState(() => _periodIndex.remove(_period)),
                icon: const Icon(Icons.today_rounded, size: 18),
                label: const Text('กลับไปช่วงที่มีวันนี้'),
              ),
          ],
        ),
        const SizedBox(height: 14),
        PeriodTiles(tiles: tiles),
        const SizedBox(height: 14),
        if (rows.isEmpty)
          _buildEmptyCard('ไม่พบชื่อของท่านในรายชื่อครูของระบบ')
        else if (seeAll)
          TeacherPeriodTable(
            data: g,
            period: period,
            sortKey: _sortKey,
            onSort: (k) => setState(() => _sortKey = _sortKey == k ? '' : k),
            onCellTap: _onGridCellTap,
            onNameTap: _showTeacherDetail,
            onWeekTap: (w) => _setPeriod('week', w),
            onMonthTap: (k) => _setPeriod('month', k),
          )
        else
          TeacherMyPeriodView(
            data: g,
            period: period,
            row: rows.first,
            onCellTap: (slot) => _onGridCellTap(rows.first, slot),
            onMonthTap: (k) => _setPeriod('month', k),
          ),
        const SizedBox(height: 12),
        Wrap(spacing: 14, runSpacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
          for (final s in TeacherMark.order) legend(s, TeacherMark.label[s]!),
          swatch(const Color(0xFFE2E8F0), 'วันหยุด'),
          swatch(const Color(0xFFFDE68A), 'วันนี้'),
          const Text('นับเฉพาะวันเรียนที่ผ่านมาแล้ว • "มา" รวม ส ขส ร', style: TextStyle(fontSize: 12.5, color: Color(0xFF64748B))),
        ]),
        const SizedBox(height: 6),
        Text(hint, style: TextStyle(fontSize: 12.5, color: primaryColor, fontWeight: FontWeight.w600)),
      ]),
      padding: EdgeInsets.all(narrow ? 12 : 18),
    );

    return RefreshIndicator(
      onRefresh: _loadGrid,
      child: ListView(
        padding: EdgeInsets.all(narrow ? 12 : 24),
        children: [
          if (todayBox != null) ...[todayBox, const SizedBox(height: 14)],
          mainCard,
          const SizedBox(height: 24),
        ],
      ),
    );
  }

  Widget _buildTopNavButton({
    required int index,
    required IconData icon,
    required String label,
    required String sublabel,
    required Color primaryColor,
  }) {
    final isSelected = _currentView == index;
    final narrow = MediaQuery.of(context).size.width < 700;

    return InkWell(
      borderRadius: BorderRadius.circular(12),
      onTap: () => setState(() => _currentView = index),
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 200),
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
        decoration: BoxDecoration(
          color: isSelected ? primaryColor.withValues(alpha: 0.08) : const Color(0xFFF8FAFC),
          borderRadius: BorderRadius.circular(12),
          border: Border.all(
            color: isSelected ? primaryColor : Colors.grey.shade300,
            width: isSelected ? 2 : 1,
          ),
        ),
        child: Row(
          children: [
            Container(
              padding: const EdgeInsets.all(8),
              decoration: BoxDecoration(
                color: isSelected ? primaryColor : Colors.grey.shade200,
                borderRadius: BorderRadius.circular(10),
              ),
              child: Icon(
                icon,
                color: isSelected ? Colors.white : Colors.grey.shade700,
                size: 20,
              ),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    label,
                    style: TextStyle(
                      fontSize: 14.5,
                      fontWeight: isSelected ? FontWeight.bold : FontWeight.w600,
                      color: isSelected ? primaryColor : const Color(0xFF1E293B),
                    ),
                  ),
                  if (!narrow) Text(
                    sublabel,
                    style: TextStyle(
                      fontSize: 11,
                      color: isSelected ? primaryColor.withValues(alpha: 0.8) : Colors.grey.shade500,
                    ),
                  ),
                ],
              ),
            ),
            if (isSelected)
              Icon(Icons.check_circle_rounded, color: primaryColor, size: 18),
          ],
        ),
      ),
    );
  }

  // -------------------------------------------------------------
  // VIEW 3: เขียนใบลาป่วย ลากิจส่วนตัว ลาคลอด ลาอุปสมบท / ขอเข้าสาย
  // -------------------------------------------------------------
  Widget _buildWriteLeaveFormView() {
    final narrow = MediaQuery.of(context).size.width < 600;
    return ListView(
      padding: EdgeInsets.all(narrow ? 12 : 24),
      children: [
        OfficialLeaveForm(
          apiService: widget.apiService,
          onSaved: _reloadAll,
        ),
        const SizedBox(height: 32),
      ],
    );
  }

  // -------------------------------------------------------------
  // VIEW 1: สถิติวันลา จำนวนวันลา และประวัติเหตุผลของตัวเอง
  // -------------------------------------------------------------
  Widget _buildStatsAndHistoryView(Color primaryColor) {
    final activeLeaves = _myLeaves.where((e) {
      final st = (e['status'] ?? 'pending').toString();
      return st != 'rejected' && st != 'cancelled';
    }).toList();

    final kijLeaves = activeLeaves.where((e) => e['leave_type'] == 'ลากิจ').toList();
    final puayLeaves = activeLeaves.where((e) => e['leave_type'] == 'ลาป่วย').toList();
    final otherFullLeaves = activeLeaves
        .where((e) => e['leave_type'] == 'ลาคลอด' || e['leave_type'] == 'ลาอุปสมบท')
        .toList();
    final lateLeaves = activeLeaves.where((e) => e['leave_type'] == 'ขอเข้าสาย').toList();

    final kijTimes = kijLeaves.length;
    final kijDays = kijLeaves.fold<int>(0, (sum, e) => sum + ((e['days_count'] as int?) ?? 1));

    final puayTimes = puayLeaves.length;
    final puayDays = puayLeaves.fold<int>(0, (sum, e) => sum + ((e['days_count'] as int?) ?? 1));

    final otherTimes = otherFullLeaves.length;
    final otherDays = otherFullLeaves.fold<int>(0, (sum, e) => sum + ((e['days_count'] as int?) ?? 1));

    final lateTimes = lateLeaves.length;
    final totalLeaveTimes = kijTimes + puayTimes + otherTimes;
    final totalLeaveDays = kijDays + puayDays + otherDays;

    return ListView(
      padding: const EdgeInsets.all(24),
      children: [
        // 1. STATS OVERVIEW CARDS
        Row(
          children: [
            Expanded(
              child: _buildSummaryCard(
                title: 'สถิติลากิจส่วนตัวสะสม',
                value: kijTimes > 0 ? '$kijTimes ครั้ง ($kijDays วัน)' : '0 ครั้ง (0 วัน)',
                color: const Color(0xFFD97706),
                icon: Icons.business_center_rounded,
                subtitle: 'ลากิจส่วนตัว $kijTimes ครั้ง • สะสม $kijDays วัน',
              ),
            ),
            const SizedBox(width: 14),
            Expanded(
              child: _buildSummaryCard(
                title: 'สถิติลาป่วยสะสม',
                value: puayTimes > 0 ? '$puayTimes ครั้ง ($puayDays วัน)' : '0 ครั้ง (0 วัน)',
                color: const Color(0xFF059669),
                icon: Icons.healing_rounded,
                subtitle: 'ลาป่วย $puayTimes ครั้ง • สะสม $puayDays วัน',
              ),
            ),
            const SizedBox(width: 14),
            Expanded(
              child: _buildSummaryCard(
                title: 'ขอเข้าสายสะสม',
                value: '$lateTimes ครั้ง',
                color: const Color(0xFF2563EB),
                icon: Icons.access_time_filled_rounded,
                subtitle: 'บันทึกแจ้งขอเข้าสาย $lateTimes ครั้ง',
              ),
            ),
            const SizedBox(width: 14),
            Expanded(
              child: _buildSummaryCard(
                title: 'รวมการลาทั้งหมด',
                value: totalLeaveTimes > 0 ? '$totalLeaveTimes ครั้ง ($totalLeaveDays วัน)' : '0 ครั้ง (0 วัน)',
                color: const Color(0xFF7C3AED),
                icon: Icons.date_range_rounded,
                subtitle: otherTimes > 0
                    ? 'ป่วย + กิจส่วนตัว + คลอด/อุปสมบท ($otherDays วัน)'
                    : 'ลาป่วย + ลากิจส่วนตัว รวมสะสม',
              ),
            ),
          ],
        ),
        const SizedBox(height: 24),

        // 2. SECTION HEADER
        Wrap(
          alignment: WrapAlignment.spaceBetween,
          crossAxisAlignment: WrapCrossAlignment.center,
          spacing: 12,
          runSpacing: 10,
          children: [
            const Text(
              'ประวัติการขอลาและขอเข้าสายของฉัน (พร้อมเหตุผลแต่ละครั้ง)',
              style: TextStyle(
                fontSize: 17,
                fontWeight: FontWeight.bold,
                color: Color(0xFF0F172A),
              ),
            ),
            FilledButton.icon(
              style: FilledButton.styleFrom(
                backgroundColor: const Color(0xFF047857),
                padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
              ),
              icon: const Icon(Icons.description_rounded, size: 18),
              label: const Text('เขียนใบลาใหม่'),
              onPressed: () => setState(() => _currentView = 3),
            ),
          ],
        ),
        const SizedBox(height: 14),

        // 3. LEAVE HISTORY ITEMS
        if (_myLeaves.isEmpty)
          _buildEmptyCard('คุณยังไม่มีประวัติการบันทึกการลาหรือขอเข้าสาย')
        else
          ..._myLeaves.map((item) => _buildMyLeaveHistoryCard(item)),
      ],
    );
  }

  Widget _buildSummaryCard({
    required String title,
    required String value,
    required Color color,
    required IconData icon,
    required String subtitle,
  }) {
    return Container(
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: color.withValues(alpha: 0.25)),
        boxShadow: [
          BoxShadow(
            color: color.withValues(alpha: 0.04),
            blurRadius: 8,
            offset: const Offset(0, 3),
          ),
        ],
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              Text(title, style: TextStyle(fontSize: 13, color: Colors.grey.shade600, fontWeight: FontWeight.w600)),
              Container(
                padding: const EdgeInsets.all(8),
                decoration: BoxDecoration(
                  color: color.withValues(alpha: 0.1),
                  borderRadius: BorderRadius.circular(8),
                ),
                child: Icon(icon, color: color, size: 18),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Text(
            value,
            style: TextStyle(
              fontSize: 18,
              fontWeight: FontWeight.bold,
              color: color,
            ),
          ),
          const SizedBox(height: 4),
          Text(subtitle, style: TextStyle(fontSize: 12, color: Colors.grey.shade500)),
        ],
      ),
    );
  }

  Widget _buildMyLeaveHistoryCard(Map<String, dynamic> item) {
    final id = item['id'] as int? ?? 0;
    final type = item['leave_type'] as String? ?? 'ลากิจ';
    final startDate = item['start_date'] as String? ?? '';
    final endDate = item['end_date'] as String? ?? '';
    final arrivalTime = item['expected_arrival_time'] as String? ?? item['late_time'] as String? ?? '';
    final reason = item['reason'] as String? ?? '-';
    final phone = item['contact_phone'] as String? ?? item['phone'] as String? ?? '';
    final status = item['status'] as String? ?? 'pending';
    final createdAt = item['created_at'] as String? ?? '';
    final approvedBy = item['approved_by'] as String? ?? '';
    final daysCount = item['days_count'] as int? ?? 1;

    final color = _getTypeColor(type);
    final icon = _getTypeIcon(type);

    String durationText;
    if (type == 'ขอเข้าสาย') {
      durationText = 'ขอเข้าสาย 1 ครั้ง (เวลา $arrivalTime น.)';
    } else {
      durationText = '1 ครั้ง ($daysCount วัน)';
    }

    String dateText;
    if (type == 'ขอเข้าสาย' || startDate == endDate || endDate.isEmpty) {
      dateText = '${_formatThaiDate(startDate)} (1 ครั้ง)';
    } else {
      dateText = '${_formatThaiDate(startDate)} ถึง ${_formatThaiDate(endDate)} (1 ครั้ง $daysCount วัน)';
    }

    return Container(
      margin: const EdgeInsets.only(bottom: 14),
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: Colors.grey.shade200),
        boxShadow: [
          BoxShadow(
            color: Colors.black.withValues(alpha: 0.02),
            blurRadius: 6,
            offset: const Offset(0, 2),
          ),
        ],
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
                decoration: BoxDecoration(
                  color: color.withValues(alpha: 0.12),
                  borderRadius: BorderRadius.circular(8),
                  border: Border.all(color: color.withValues(alpha: 0.3)),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(icon, size: 16, color: color),
                    const SizedBox(width: 6),
                    Text(
                      type,
                      style: TextStyle(color: color, fontWeight: FontWeight.bold, fontSize: 13),
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 12),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                decoration: BoxDecoration(
                  color: const Color(0xFFF1F5F9),
                  borderRadius: BorderRadius.circular(6),
                ),
                child: Text(
                  durationText,
                  style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 13, color: Color(0xFF334155)),
                ),
              ),
              const Spacer(),
              _buildStatusBadge(status),
            ],
          ),
          const SizedBox(height: 12),

          Row(
            children: [
              Icon(Icons.calendar_month_rounded, size: 16, color: Colors.grey.shade600),
              const SizedBox(width: 8),
              Text(
                'วันที่ลา: $dateText',
                style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 14),
              ),
            ],
          ),
          const SizedBox(height: 8),

          Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: const Color(0xFFF8FAFC),
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: const Color(0xFFE2E8F0)),
            ),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Icon(Icons.chat_bubble_outline_rounded, size: 16, color: Colors.grey.shade600),
                const SizedBox(width: 8),
                Expanded(
                  child: RichText(
                    text: TextSpan(
                      style: const TextStyle(fontSize: 14, color: Color(0xFF1E293B)),
                      children: [
                        const TextSpan(
                          text: 'เหตุผลในการขอลา/เข้าสาย: ',
                          style: TextStyle(fontWeight: FontWeight.bold),
                        ),
                        TextSpan(text: reason),
                      ],
                    ),
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: 8),

          if (phone.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(bottom: 6),
              child: Row(
                children: [
                  Icon(Icons.phone_rounded, size: 15, color: Colors.grey.shade600),
                  const SizedBox(width: 8),
                  Text('เบอร์โทรศัพท์ติดต่อ: $phone', style: TextStyle(color: Colors.grey.shade700, fontSize: 13)),
                ],
              ),
            ),

          const Divider(height: 16),
          Wrap(
            alignment: WrapAlignment.spaceBetween,
            crossAxisAlignment: WrapCrossAlignment.center,
            spacing: 8,
            runSpacing: 6,
            children: [
              Text(
                'บันทึกคำขอเมื่อ: ${_formatThaiDate(createdAt.split(' ').first)} ${createdAt.split(' ').length > 1 ? createdAt.split(' ')[1].substring(0, 5) : ''}',
                style: TextStyle(fontSize: 12, color: Colors.grey.shade500),
              ),
              Wrap(
                spacing: 6,
                children: [
                  if (type != 'ขอเข้าสาย')
                    OutlinedButton.icon(
                      style: OutlinedButton.styleFrom(
                        foregroundColor: const Color(0xFF0F172A),
                        side: const BorderSide(color: Color(0xFFCBD5E1)),
                        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                        textStyle: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700),
                      ),
                      icon: const Icon(Icons.print_outlined, size: 16),
                      label: const Text('พิมพ์ใบลา'),
                      onPressed: () => _printSingleLeaveForm(id),
                    ),
                  OutlinedButton.icon(
                    style: OutlinedButton.styleFrom(
                      foregroundColor: const Color(0xFFD97706),
                      side: const BorderSide(color: Color(0xFFF59E0B)),
                      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                      textStyle: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700),
                    ),
                    icon: const Icon(Icons.edit_note_rounded, size: 16),
                    label: const Text('แก้ไข'),
                    onPressed: () => _showLeaveFormDialog(item),
                  ),
                  IconButton(
                    icon: const Icon(Icons.delete_outline_rounded, size: 20, color: Color(0xFFB91C1C)),
                    tooltip: 'ยกเลิกคำขอ',
                    onPressed: () => _deleteLeave(id, type),
                  ),
                ],
              ),
            ],
          ),
          if (approvedBy.isNotEmpty)
            Text(
              'รับทราบแล้วโดย: $approvedBy',
              style: const TextStyle(fontSize: 12, color: Color(0xFF059669), fontStyle: FontStyle.italic),
            ),
        ],
      ),
    );
  }

  // -------------------------------------------------------------
  // VIEW 2: สรุปสถิติรายบุคคล (รายเดือน / รายภาคเรียน) & พิมพ์รายงาน
  // -------------------------------------------------------------
  void _showTeacherPeriodLeavesDialog(Map<String, dynamic> teacherRow, String periodTitle) {
    final tName = teacherRow['teacher_name']?.toString() ?? '';
    final tCode = teacherRow['teacher_code']?.toString() ?? '';
    final leaves = ((teacherRow['leaves'] as List?) ?? const [])
        .map((e) => Map<String, dynamic>.from(e as Map))
        .toList();

    showDialog(
      context: context,
      builder: (ctx) => Dialog(
        backgroundColor: const Color(0xFFF8FAFC),
        insetPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 24),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 820, maxHeight: 720),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 14),
                decoration: const BoxDecoration(
                  color: Colors.white,
                  borderRadius: BorderRadius.vertical(top: Radius.circular(16)),
                  border: Border(bottom: BorderSide(color: Color(0xFFE2E8F0))),
                ),
                child: Row(
                  children: [
                    const Icon(Icons.person_search_rounded, color: Color(0xFF15803D), size: 22),
                    const SizedBox(width: 10),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            'รายละเอียดการลา / ขอเข้าสาย: $tName (รหัส $tCode)',
                            style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w800, color: Color(0xFF0F172A)),
                          ),
                          Text(
                            periodTitle,
                            style: const TextStyle(fontSize: 12.5, color: Color(0xFF64748B)),
                          ),
                        ],
                      ),
                    ),
                    IconButton(
                      onPressed: () => Navigator.of(ctx).pop(),
                      icon: const Icon(Icons.close_rounded),
                    ),
                  ],
                ),
              ),
              Flexible(
                child: leaves.isEmpty
                    ? Padding(
                        padding: const EdgeInsets.all(32),
                        child: _buildEmptyCard('ไม่มีรายการลาหรือขอเข้าสายในช่วงเวลานี้'),
                      )
                    : ListView.builder(
                        padding: const EdgeInsets.all(18),
                        shrinkWrap: true,
                        itemCount: leaves.length,
                        itemBuilder: (_, i) => _buildPersonnelHeadLeaveItemCard(leaves[i]),
                      ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildPersonnelHeadManagementView(Color primaryColor) {
    final ps = _periodSummary;
    final semesters = ((ps?['semesters'] as List?) ?? const [])
        .map((e) => Map<String, dynamic>.from(e as Map))
        .toList();
    final months = ((ps?['months'] as List?) ?? const [])
        .map((e) => Map<String, dynamic>.from(e as Map))
        .toList();
    final roster = ((ps?['roster'] as List?) ?? const [])
        .map((e) => Map<String, dynamic>.from(e as Map))
        .toList();
    final allRows = ((ps?['teachers'] as List?) ?? const [])
        .map((e) => Map<String, dynamic>.from(e as Map))
        .toList();
    final monthlyBreakdown = ((ps?['monthly_breakdown'] as List?) ?? const [])
        .map((e) => Map<String, dynamic>.from(e as Map))
        .toList();
    final totals = Map<String, dynamic>.from((ps?['totals'] as Map?) ?? const {});
    final periodTitle = ps?['period_title']?.toString() ?? '';

    final filteredRows = allRows.where((r) {
      if (_allLeavesSearchQuery.trim().isEmpty) return true;
      final q = _allLeavesSearchQuery.trim().toLowerCase();
      final name = (r['teacher_name'] ?? '').toString().toLowerCase();
      final code = (r['teacher_code'] ?? '').toString().toLowerCase();
      final notes = (r['date_notes'] ?? '').toString().toLowerCase();
      return name.contains(q) || code.contains(q) || notes.contains(q);
    }).toList();

    final isSingleTermBreakdown =
        _selectedFilterTeacherCode != 'all' && _reportMode == 'term' && monthlyBreakdown.isNotEmpty;

    int tot(String k) => (totals[k] as num?)?.toInt() ?? 0;

    String fmtCell(int times, int days) => times == 0 ? '–' : '$times ครั้ง ($days วัน)';
    String fmtTimes(int times) => times == 0 ? '–' : '$times ครั้ง';

    final curSemVal = (_reportTerm != null && _reportYear != null) ? '$_reportTerm|$_reportYear' : null;
    final teacherChoices = roster.isNotEmpty ? roster : _allTeachers;

    return ListView(
      padding: const EdgeInsets.all(24),
      children: [
        // 1. Management Header
        Container(
          padding: const EdgeInsets.all(18),
          decoration: BoxDecoration(
            color: Colors.white,
            borderRadius: BorderRadius.circular(14),
            border: Border.all(color: const Color(0xFF16A34A).withValues(alpha: 0.3)),
            boxShadow: [
              BoxShadow(
                color: Colors.black.withValues(alpha: 0.03),
                blurRadius: 8,
                offset: const Offset(0, 2),
              ),
            ],
          ),
          child: Wrap(
            spacing: 14,
            runSpacing: 10,
            alignment: WrapAlignment.spaceBetween,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Container(
                    padding: const EdgeInsets.all(10),
                    decoration: BoxDecoration(
                      color: const Color(0xFFDCFCE7),
                      borderRadius: BorderRadius.circular(10),
                    ),
                    child: const Icon(Icons.assessment_rounded, color: Color(0xFF15803D), size: 24),
                  ),
                  const SizedBox(width: 12),
                  Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        _canEditOthers
                            ? 'สรุปสถิติการลารายบุคคล & พิมพ์รายงาน (สิทธิ์หัวหน้าบุคคล)'
                            : 'สรุปสถิติการลาของครูรายบุคคล & พิมพ์รายงาน',
                        style: const TextStyle(fontSize: 16, fontWeight: FontWeight.bold, color: Color(0xFF0F172A)),
                      ),
                      Text(
                        'แบ่งเป็นสรุปรายเดือน และสรุปรายภาคเรียน (ข้อมูลรายบุคคล ครู 1 ท่านต่อ 1 แถว)',
                        style: const TextStyle(fontSize: 12.5, color: Color(0xFF64748B)),
                      ),
                    ],
                  ),
                ],
              ),

              Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  ElevatedButton.icon(
                    style: ElevatedButton.styleFrom(
                      backgroundColor: const Color(0xFF1B0B38),
                      foregroundColor: const Color(0xFFFFD95A),
                      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
                      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                      elevation: 2,
                    ),
                    icon: const Icon(Icons.print_rounded, size: 18),
                    label: Text(
                      _reportMode == 'month' ? 'พิมพ์สรุปรายเดือน (A4)' : 'พิมพ์สรุปรายภาคเรียน (A4)',
                      style: const TextStyle(fontWeight: FontWeight.bold),
                    ),
                    onPressed: _printLeaveReport,
                  ),
                  const SizedBox(width: 8),
                  OutlinedButton.icon(
                    style: OutlinedButton.styleFrom(
                      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 12),
                      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                    ),
                    icon: (_loadingPeriodSummary || _isLoadingAllLeaves)
                        ? const SizedBox(width: 14, height: 14, child: CircularProgressIndicator(strokeWidth: 2))
                        : const Icon(Icons.refresh_rounded, size: 18),
                    label: const Text('รีเฟรช'),
                    onPressed: _loadingPeriodSummary
                        ? null
                        : () {
                            _loadPeriodSummary();
                            _loadAllLeaves();
                          },
                  ),
                ],
              ),
            ],
          ),
        ),
        const SizedBox(height: 14),

        // 2. Mode Switch (สรุปรายเดือน | สรุปรายภาคเรียน) + Semester + Teacher Filter + Month Pills
        Container(
          padding: const EdgeInsets.all(16),
          decoration: BoxDecoration(
            color: Colors.white,
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: const Color(0xFFCBD5E1)),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Wrap(
                spacing: 12,
                runSpacing: 10,
                alignment: WrapAlignment.spaceBetween,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  Wrap(
                    spacing: 12,
                    runSpacing: 10,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    children: [
                      SegmentedButton<String>(
                        segments: const [
                          ButtonSegment(
                            value: 'month',
                            icon: Icon(Icons.calendar_view_month_rounded, size: 18),
                            label: Text('สรุปรายเดือน'),
                          ),
                          ButtonSegment(
                            value: 'term',
                            icon: Icon(Icons.date_range_rounded, size: 18),
                            label: Text('สรุปรายภาคเรียน'),
                          ),
                        ],
                        selected: {_reportMode},
                        onSelectionChanged: (v) {
                          setState(() => _reportMode = v.first);
                          _loadPeriodSummary();
                        },
                      ),
                      if (semesters.isNotEmpty)
                        Container(
                          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 2),
                          decoration: BoxDecoration(
                            color: const Color(0xFFF8FAFC),
                            borderRadius: BorderRadius.circular(8),
                            border: Border.all(color: const Color(0xFFCBD5E1)),
                          ),
                          child: DropdownButton<String>(
                            value: semesters.any((s) => '${s['term']}|${s['year']}' == curSemVal)
                                ? curSemVal
                                : '${semesters.last['term']}|${semesters.last['year']}',
                            underline: const SizedBox.shrink(),
                            isDense: true,
                            items: semesters.map((s) {
                              final v = '${s['term']}|${s['year']}';
                              return DropdownMenuItem(
                                value: v,
                                child: Text('ภาคเรียนที่ ${s['term']}/${s['year']}', style: const TextStyle(fontSize: 13.5)),
                              );
                            }).toList(),
                            onChanged: (val) {
                              if (val == null) return;
                              final parts = val.split('|');
                              setState(() {
                                _reportTerm = parts[0];
                                _reportYear = parts[1];
                                _reportMonth = null;
                              });
                              _loadPeriodSummary();
                            },
                          ),
                        ),
                      Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          const Text('เป้าหมาย:', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 13)),
                          const SizedBox(width: 6),
                          Container(
                            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 2),
                            decoration: BoxDecoration(
                              color: const Color(0xFFF8FAFC),
                              borderRadius: BorderRadius.circular(8),
                              border: Border.all(color: const Color(0xFFCBD5E1)),
                            ),
                            child: DropdownButton<String>(
                              value: _selectedFilterTeacherCode == 'all' ||
                                      teacherChoices.any((t) => t['teacher_code']?.toString() == _selectedFilterTeacherCode)
                                  ? _selectedFilterTeacherCode
                                  : 'all',
                              underline: const SizedBox.shrink(),
                              isDense: true,
                              items: [
                                const DropdownMenuItem(value: 'all', child: Text('ครูทุกคน (สรุปรายบุคคล)')),
                                ...teacherChoices.map((t) {
                                  final c = t['teacher_code']?.toString() ?? '';
                                  final n = t['teacher_name']?.toString() ?? '';
                                  return DropdownMenuItem(value: c, child: Text('$n (รหัส $c)'));
                                }),
                              ],
                              onChanged: (val) {
                                if (val == null) return;
                                setState(() => _selectedFilterTeacherCode = val);
                                _loadPeriodSummary();
                              },
                            ),
                          ),
                        ],
                      ),
                    ],
                  ),

                  SizedBox(
                    width: 240,
                    child: TextField(
                      decoration: InputDecoration(
                        isDense: true,
                        prefixIcon: const Icon(Icons.search_rounded, size: 18),
                        hintText: 'ค้นหาชื่อครู หรือวันที่ลา...',
                        contentPadding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                        border: OutlineInputBorder(borderRadius: BorderRadius.circular(8)),
                      ),
                      onChanged: (val) => setState(() => _allLeavesSearchQuery = val),
                    ),
                  ),
                ],
              ),

              // Month selector pills when in monthly summary mode
              if (_reportMode == 'month' && months.isNotEmpty) ...[
                const SizedBox(height: 12),
                const Divider(height: 1, color: Color(0xFFE2E8F0)),
                const SizedBox(height: 10),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    const Text('เลือกเดือน:', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 13, color: Color(0xFF334155))),
                    ...months.map((m) {
                      final key = m['key']?.toString() ?? '';
                      final label = m['label']?.toString() ?? key;
                      final cnt = (m['record_count'] as num?)?.toInt() ?? 0;
                      final selected = key == _reportMonth;
                      return ChoiceChip(
                        label: Text(
                          cnt > 0 ? '$label ($cnt)' : label,
                          style: TextStyle(
                            fontSize: 13,
                            fontWeight: selected ? FontWeight.w800 : FontWeight.w500,
                            color: selected ? Colors.white : const Color(0xFF1E293B),
                          ),
                        ),
                        selected: selected,
                        selectedColor: const Color(0xFF047857),
                        backgroundColor: const Color(0xFFF8FAFC),
                        onSelected: (v) {
                          if (!v || key == _reportMonth) return;
                          setState(() => _reportMonth = key);
                          _loadPeriodSummary();
                        },
                      );
                    }),
                  ],
                ),
              ],
            ],
          ),
        ),
        const SizedBox(height: 16),

        if (_periodSummaryError != null)
          Container(
            padding: const EdgeInsets.all(16),
            decoration: BoxDecoration(
              color: const Color(0xFFFEF2F2),
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: const Color(0xFFFECACA)),
            ),
            child: Text('โหลดข้อมูลสรุปไม่สำเร็จ: $_periodSummaryError', style: const TextStyle(color: Color(0xFF991B1B))),
          )
        else if (_loadingPeriodSummary && ps == null)
          const Center(child: Padding(padding: EdgeInsets.all(48), child: CircularProgressIndicator()))
        else ...[
          // 3. Period Banner & Summary Strip
          if (periodTitle.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(bottom: 10),
              child: Row(
                children: [
                  const Icon(Icons.event_note_rounded, size: 18, color: Color(0xFF047857)),
                  const SizedBox(width: 6),
                  Expanded(
                    child: Text(
                      periodTitle,
                      style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w800, color: Color(0xFF0F172A)),
                    ),
                  ),
                  if (_canEditOthers)
                    const Text(
                      'คลิกปุ่ม "ดู/แก้ไข" ท้ายแถวเพื่อจัดการใบลารายฉบับของครูท่านนั้น',
                      style: TextStyle(fontSize: 12, color: Color(0xFF64748B)),
                    ),
                ],
              ),
            ),

          Wrap(
            spacing: 12,
            runSpacing: 10,
            children: [
              _buildCompactMetric('ลาป่วยรวม', fmtCell(tot('puay_times'), tot('puay_days')), const Color(0xFFDC2626)),
              _buildCompactMetric('ลากิจส่วนตัวรวม', fmtCell(tot('kij_times'), tot('kij_days')), const Color(0xFFD97706)),
              _buildCompactMetric(
                'ลาคลอด / อุปสมบท',
                fmtCell(tot('mat_times') + tot('ord_times'), tot('mat_days') + tot('ord_days')),
                const Color(0xFFDB2777),
              ),
              _buildCompactMetric('รวมวันลาทั้งหมด', fmtCell(tot('total_leave_times'), tot('total_leave_days')), const Color(0xFF059669)),
              _buildCompactMetric('ขอเข้าสายรวม', fmtTimes(tot('late_times')), const Color(0xFF4F46E5)),
            ],
          ),
          const SizedBox(height: 16),

          // 4. Per-Teacher Summary Table (1 row per teacher — NOT scattered!)
          Container(
            decoration: BoxDecoration(
              color: Colors.white,
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: const Color(0xFFCBD5E1)),
            ),
            clipBehavior: Clip.antiAlias,
            child: SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              child: ConstrainedBox(
                constraints: BoxConstraints(minWidth: MediaQuery.of(context).size.width - 72),
                child: DataTable(
                  headingRowColor: WidgetStateProperty.all(const Color(0xFFF1F5F9)),
                  headingTextStyle: const TextStyle(
                    fontWeight: FontWeight.w800,
                    fontSize: 13,
                    color: Color(0xFF0F172A),
                  ),
                  dataRowMinHeight: 46,
                  dataRowMaxHeight: 62,
                  columnSpacing: 18,
                  horizontalMargin: 16,
                  columns: [
                    const DataColumn(label: Text('ที่')),
                    DataColumn(label: Text(isSingleTermBreakdown ? 'เดือน' : 'ชื่อ - สกุลครู')),
                    const DataColumn(label: Text('ลาป่วย\n(ครั้ง / วัน)')),
                    const DataColumn(label: Text('ลากิจส่วนตัว\n(ครั้ง / วัน)')),
                    const DataColumn(label: Text('ลาคลอด/อุปสมบท\n(ครั้ง / วัน)')),
                    const DataColumn(label: Text('รวมวันลา\n(ครั้ง / วัน)')),
                    const DataColumn(label: Text('ขอเข้าสาย\n(ครั้ง)')),
                    const DataColumn(label: Text('สรุปวันที่ลา / เข้าสาย')),
                    const DataColumn(label: Text('รายละเอียด')),
                  ],
                  rows: [
                    if (isSingleTermBreakdown)
                      for (var i = 0; i < monthlyBreakdown.length; i++)
                        _buildSummaryDataRow(
                          index: i + 1,
                          title: monthlyBreakdown[i]['month_label']?.toString() ?? '',
                          subtitle: allRows.isNotEmpty ? (allRows.first['teacher_name']?.toString() ?? '') : '',
                          row: monthlyBreakdown[i],
                          onInspect: () => _showTeacherPeriodLeavesDialog(
                            {
                              'teacher_name': allRows.isNotEmpty ? allRows.first['teacher_name'] : '',
                              'teacher_code': _selectedFilterTeacherCode,
                              'leaves': monthlyBreakdown[i]['leaves'] ?? const [],
                            },
                            'ประจำเดือน${monthlyBreakdown[i]['month_label'] ?? ''}',
                          ),
                        )
                    else
                      for (var i = 0; i < filteredRows.length; i++)
                        _buildSummaryDataRow(
                          index: i + 1,
                          title: filteredRows[i]['teacher_name']?.toString() ?? '',
                          subtitle: 'รหัส ${filteredRows[i]['teacher_code'] ?? ''} • ${filteredRows[i]['position'] ?? 'ครู'}',
                          row: filteredRows[i],
                          onInspect: () => _showTeacherPeriodLeavesDialog(filteredRows[i], periodTitle),
                        ),

                    // Grand total row
                    DataRow(
                      color: WidgetStateProperty.all(const Color(0xFFF8FAFC)),
                      cells: [
                        const DataCell(Text('')),
                        const DataCell(
                          Text('รวมทั้งสิ้น', style: TextStyle(fontWeight: FontWeight.w900, fontSize: 13.5, color: Color(0xFF0F172A))),
                        ),
                        DataCell(Text(fmtCell(tot('puay_times'), tot('puay_days')), style: const TextStyle(fontWeight: FontWeight.w800))),
                        DataCell(Text(fmtCell(tot('kij_times'), tot('kij_days')), style: const TextStyle(fontWeight: FontWeight.w800))),
                        DataCell(Text(
                          fmtCell(tot('mat_times') + tot('ord_times'), tot('mat_days') + tot('ord_days')),
                          style: const TextStyle(fontWeight: FontWeight.w800),
                        )),
                        DataCell(Text(
                          fmtCell(tot('total_leave_times'), tot('total_leave_days')),
                          style: const TextStyle(fontWeight: FontWeight.w900, color: Color(0xFF047857)),
                        )),
                        DataCell(Text(fmtTimes(tot('late_times')), style: const TextStyle(fontWeight: FontWeight.w800, color: Color(0xFF4338CA)))),
                        DataCell(Text(
                          'ผู้ลา ${tot('teachers_with_leave')} คน • เข้าสาย ${tot('teachers_with_late')} คน',
                          style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: Color(0xFF475569)),
                        )),
                        const DataCell(SizedBox.shrink()),
                      ],
                    ),
                  ],
                ),
              ),
            ),
          ),
        ],
      ],
    );
  }

  Widget _buildCompactMetric(String label, String value, Color color) {
    return Container(
      constraints: const BoxConstraints(minWidth: 165),
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(10),
        border: Border(
          left: BorderSide(color: color, width: 4),
          top: const BorderSide(color: Color(0xFFE2E8F0)),
          right: const BorderSide(color: Color(0xFFE2E8F0)),
          bottom: const BorderSide(color: Color(0xFFE2E8F0)),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          Text(label, style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: Color(0xFF475569))),
          const SizedBox(height: 2),
          Text(
            value,
            style: TextStyle(
              fontSize: 15.5,
              fontWeight: FontWeight.w800,
              color: value == '–' ? const Color(0xFF94A3B8) : color,
              fontFeatures: const [FontFeature.tabularFigures()],
            ),
          ),
        ],
      ),
    );
  }

  DataRow _buildSummaryDataRow({
    required int index,
    required String title,
    required String subtitle,
    required Map<String, dynamic> row,
    required VoidCallback onInspect,
  }) {
    int v(String k) => (row[k] as num?)?.toInt() ?? 0;
    final puayT = v('puay_times'), puayD = v('puay_days');
    final kijT = v('kij_times'), kijD = v('kij_days');
    final otherT = v('mat_times') + v('ord_times');
    final otherD = v('mat_days') + v('ord_days');
    final totT = v('total_leave_times'), totD = v('total_leave_days');
    final lateT = v('late_times');
    final recCnt = v('total_records');
    final notes = row['date_notes']?.toString() ?? '-';

    Widget cellVal(int t, int d, {Color activeColor = const Color(0xFF0F172A), bool bold = false}) {
      if (t == 0) return const Text('–', style: TextStyle(color: Color(0xFF94A3B8)));
      return Text(
        '$t ครั้ง ($d วัน)',
        style: TextStyle(
          fontWeight: bold ? FontWeight.w800 : FontWeight.w600,
          color: activeColor,
          fontSize: 13,
          fontFeatures: const [FontFeature.tabularFigures()],
        ),
      );
    }

    return DataRow(
      cells: [
        DataCell(Text('$index', style: const TextStyle(color: Color(0xFF64748B), fontSize: 13))),
        DataCell(
          Column(
            mainAxisAlignment: MainAxisAlignment.center,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(title, style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13.5, color: Color(0xFF0F172A))),
              if (subtitle.isNotEmpty)
                Text(subtitle, style: const TextStyle(fontSize: 11.5, color: Color(0xFF64748B))),
            ],
          ),
        ),
        DataCell(cellVal(puayT, puayD, activeColor: const Color(0xFFB91C1C))),
        DataCell(cellVal(kijT, kijD, activeColor: const Color(0xFFB45309))),
        DataCell(cellVal(otherT, otherD, activeColor: const Color(0xFF9D174D))),
        DataCell(cellVal(totT, totD, activeColor: const Color(0xFF047857), bold: true)),
        DataCell(
          lateT == 0
              ? const Text('–', style: TextStyle(color: Color(0xFF94A3B8)))
              : Text(
                  '$lateT ครั้ง',
                  style: const TextStyle(fontWeight: FontWeight.w700, color: Color(0xFF4338CA), fontSize: 13),
                ),
        ),
        DataCell(
          ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 260),
            child: Text(
              notes,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 12,
                color: notes == '-' ? const Color(0xFF94A3B8) : const Color(0xFF334155),
              ),
            ),
          ),
        ),
        DataCell(
          recCnt > 0
              ? OutlinedButton.icon(
                  style: OutlinedButton.styleFrom(
                    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                    minimumSize: const Size(0, 34),
                    side: const BorderSide(color: Color(0xFFCBD5E1)),
                  ),
                  onPressed: onInspect,
                  icon: Icon(_canEditOthers ? Icons.edit_note_rounded : Icons.visibility_outlined, size: 16),
                  label: Text(
                    _canEditOthers ? 'ดู/แก้ไข ($recCnt)' : 'ดู ($recCnt)',
                    style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700),
                  ),
                )
              : const Text('–', style: TextStyle(color: Color(0xFFCBD5E1))),
        ),
      ],
    );
  }

  Widget _buildPersonnelHeadLeaveItemCard(Map<String, dynamic> item) {
    final id = item['id'] as int? ?? 0;
    final teacherCode = item['teacher_code']?.toString() ?? '';
    final teacherName = item['teacher_name']?.toString() ?? '';
    final type = item['leave_type'] as String? ?? 'ลากิจ';
    final startDate = item['start_date'] as String? ?? '';
    final endDate = item['end_date'] as String? ?? '';
    final arrivalTime = item['expected_arrival_time'] as String? ?? item['late_time'] as String? ?? '';
    final reason = item['reason'] as String? ?? '-';
    final phone = item['contact_phone'] as String? ?? item['phone'] as String? ?? '';
    final status = item['status'] as String? ?? 'pending';
    final createdAt = item['created_at'] as String? ?? '';
    final daysCount = item['days_count'] as int? ?? 1;

    final color = _getTypeColor(type);
    final icon = _getTypeIcon(type);

    String durationText;
    if (type == 'ขอเข้าสาย') {
      durationText = 'ขอเข้าสาย 1 ครั้ง (เวลา $arrivalTime น.)';
    } else {
      durationText = '1 ครั้ง ($daysCount วัน)';
    }

    String dateText;
    if (type == 'ขอเข้าสาย' || startDate == endDate || endDate.isEmpty) {
      dateText = '${_formatThaiDate(startDate)} (1 ครั้ง)';
    } else {
      dateText = '${_formatThaiDate(startDate)} ถึง ${_formatThaiDate(endDate)} (1 ครั้ง $daysCount วัน)';
    }

    return Container(
      margin: const EdgeInsets.only(bottom: 14),
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: Colors.grey.shade300),
        boxShadow: [
          BoxShadow(
            color: Colors.black.withValues(alpha: 0.03),
            blurRadius: 6,
            offset: const Offset(0, 2),
          ),
        ],
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          // Row 1: Teacher Name & Code + Leave Type + Status
          Row(
            children: [
              CircleAvatar(
                radius: 14,
                backgroundColor: const Color(0xFFDCFCE7),
                child: const Icon(Icons.person, size: 16, color: Color(0xFF15803D)),
              ),
              const SizedBox(width: 8),
              Text(
                'ครู$teacherName',
                style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 15, color: Color(0xFF0F172A)),
              ),
              const SizedBox(width: 8),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                decoration: BoxDecoration(
                  color: const Color(0xFFF1F5F9),
                  borderRadius: BorderRadius.circular(4),
                ),
                child: Text('รหัส $teacherCode', style: const TextStyle(fontSize: 11, color: Color(0xFF475569))),
              ),
              const SizedBox(width: 12),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                decoration: BoxDecoration(
                  color: color.withValues(alpha: 0.12),
                  borderRadius: BorderRadius.circular(8),
                  border: Border.all(color: color.withValues(alpha: 0.3)),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(icon, size: 14, color: color),
                    const SizedBox(width: 4),
                    Text(type, style: TextStyle(color: color, fontWeight: FontWeight.bold, fontSize: 12)),
                  ],
                ),
              ),
              const SizedBox(width: 8),
              Text(durationText, style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.bold, color: Color(0xFF334155))),
              const Spacer(),
              _buildStatusBadge(status),
            ],
          ),
          const SizedBox(height: 10),

          // Date
          Row(
            children: [
              Icon(Icons.calendar_month_rounded, size: 16, color: Colors.grey.shade600),
              const SizedBox(width: 8),
              Text('ช่วงวันที่ลา: $dateText', style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 13.5)),
            ],
          ),
          const SizedBox(height: 8),

          // Reason Box
          Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: const Color(0xFFF8FAFC),
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: const Color(0xFFE2E8F0)),
            ),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Icon(Icons.chat_bubble_outline_rounded, size: 16, color: Colors.grey.shade600),
                const SizedBox(width: 8),
                Expanded(
                  child: RichText(
                    text: TextSpan(
                      style: const TextStyle(fontSize: 13.5, color: Color(0xFF1E293B)),
                      children: [
                        const TextSpan(text: 'เหตุผล: ', style: TextStyle(fontWeight: FontWeight.bold)),
                        TextSpan(text: reason),
                      ],
                    ),
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: 8),

          if (phone.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(bottom: 6),
              child: Row(
                children: [
                  Icon(Icons.phone_rounded, size: 14, color: Colors.grey.shade600),
                  const SizedBox(width: 6),
                  Text('โทร: $phone', style: TextStyle(color: Colors.grey.shade700, fontSize: 12.5)),
                ],
              ),
            ),

          const Divider(height: 16),

          // Footer: Timestamp + Action Buttons (Print single form / Edit / Delete)
          Wrap(
            alignment: WrapAlignment.spaceBetween,
            crossAxisAlignment: WrapCrossAlignment.center,
            spacing: 8,
            runSpacing: 6,
            children: [
              Text(
                'ยื่นเมื่อ: ${_formatThaiDate(createdAt.split(' ').first)}',
                style: TextStyle(fontSize: 12, color: Colors.grey.shade500),
              ),
              Wrap(
                spacing: 8,
                runSpacing: 6,
                children: [
                  if (type != 'ขอเข้าสาย')
                    OutlinedButton.icon(
                      style: OutlinedButton.styleFrom(
                        foregroundColor: const Color(0xFF0F172A),
                        side: const BorderSide(color: Color(0xFFCBD5E1)),
                        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                        textStyle: const TextStyle(fontSize: 12, fontWeight: FontWeight.bold),
                      ),
                      icon: const Icon(Icons.print_outlined, size: 16),
                      label: const Text('พิมพ์ใบลา'),
                      onPressed: () => _printSingleLeaveForm(id),
                    ),
                  if (_canEditOthers) ...[
                    OutlinedButton.icon(
                      style: OutlinedButton.styleFrom(
                        foregroundColor: const Color(0xFFD97706),
                        side: const BorderSide(color: Color(0xFFF59E0B)),
                        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                        textStyle: const TextStyle(fontSize: 12, fontWeight: FontWeight.bold),
                      ),
                      icon: const Icon(Icons.edit_note_rounded, size: 16),
                      label: const Text('แก้ไขข้อมูล'),
                      onPressed: () => _showLeaveFormDialog(item),
                    ),
                    OutlinedButton.icon(
                      style: OutlinedButton.styleFrom(
                        foregroundColor: const Color(0xFFB91C1C),
                        side: BorderSide(color: Colors.red.shade300),
                        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                        textStyle: const TextStyle(fontSize: 12, fontWeight: FontWeight.bold),
                      ),
                      icon: const Icon(Icons.delete_outline_rounded, size: 16),
                      label: const Text('ยกเลิกคำขอ'),
                      onPressed: () => _deleteLeave(id, type),
                    ),
                  ],
                ],
              ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildStatusBadge(String status) {
    Color bg;
    Color fg;
    String label;
    IconData icon;

    if (status == 'approved') {
      bg = const Color(0xFFDCFCE7);
      fg = const Color(0xFF15803D);
      label = 'อนุมัติแล้ว';
      icon = Icons.check_circle_rounded;
    } else if (status == 'rejected') {
      bg = const Color(0xFFFEE2E2);
      fg = const Color(0xFFB91C1C);
      label = 'ไม่อนุมัติ';
      icon = Icons.cancel_rounded;
    } else {
      bg = const Color(0xFFFEF3C7);
      fg = const Color(0xFFB45309);
      label = 'รออนุมัติ';
      icon = Icons.hourglass_top_rounded;
    }

    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(6),
        border: Border.all(color: fg.withValues(alpha: 0.3)),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(icon, size: 14, color: fg),
          const SizedBox(width: 4),
          Text(label, style: TextStyle(fontSize: 12, fontWeight: FontWeight.bold, color: fg)),
        ],
      ),
    );
  }

  Widget _buildEmptyCard(String text) {
    return Container(
      padding: const EdgeInsets.all(48),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: Colors.grey.shade200),
      ),
      child: Center(
        child: Column(
          children: [
            Icon(Icons.event_available_rounded, size: 56, color: Colors.grey.shade300),
            const SizedBox(height: 12),
            Text(
              text,
              style: TextStyle(color: Colors.grey.shade600, fontSize: 15, fontWeight: FontWeight.w500),
            ),
          ],
        ),
      ),
    );
  }
}
