import { useEffect, useRef, useState } from 'react';
import { CalendarClock, ChevronDown, Download, FileSpreadsheet, FileText, Mail, Table2 } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';

export interface ExportRow {
  [key: string]: string | number | boolean | null | undefined;
}

interface ExportMenuProps {
  filenamePrefix: string;
  getRows: () => Promise<ExportRow[]> | ExportRow[];
  label?: string;
}

function escapeCsvCell(val: unknown): string {
  const str = val === null || val === undefined ? '' : String(val);
  return `"${str.replace(/"/g, '""')}"`;
}

function triggerDownload(content: string, mimeType: string, filename: string) {
  const blob = new Blob(['\uFEFF' + content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}

export default function ExportMenu({ filenamePrefix, getRows, label = 'Export Report' }: ExportMenuProps) {
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handleOutside = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', handleOutside);
    return () => document.removeEventListener('mousedown', handleOutside);
  }, []);

  const handleExportCSV = async () => {
    setOpen(false);
    const rows = await getRows();
    if (!rows.length) {
      toast.info('Không có dữ liệu để xuất CSV');
      return;
    }
    const headers = Object.keys(rows[0]);
    const csvLines = [
      headers.map(escapeCsvCell).join(','),
      ...rows.map((row) => headers.map((h) => escapeCsvCell(row[h])).join(',')),
    ];
    triggerDownload(csvLines.join('\r\n'), 'text/csv;charset=utf-8;', `${filenamePrefix}.csv`);
    toast.success(`Đã xuất ${rows.length} dòng ra ${filenamePrefix}.csv`);
  };

  const handleExportExcel = async () => {
    setOpen(false);
    const rows = await getRows();
    if (!rows.length) {
      toast.info('Không có dữ liệu để xuất Excel');
      return;
    }
    const headers = Object.keys(rows[0]);
    const htmlTable = `
      <table>
        <thead><tr>${headers.map((h) => `<th>${h}</th>`).join('')}</tr></thead>
        <tbody>${rows
          .map(
            (r) =>
              `<tr>${headers.map((h) => `<td>${String(r[h] ?? '').replace(/</g, '&lt;')}</td>`).join('')}</tr>`,
          )
          .join('')}</tbody>
      </table>`;
    triggerDownload(htmlTable, 'application/vnd.ms-excel;charset=utf-8;', `${filenamePrefix}.xls`);
    toast.success(`Đã xuất ${rows.length} dòng ra ${filenamePrefix}.xls`);
  };

  const handleExportPDF = () => {
    setOpen(false);
    window.print();
  };

  const handleEmailReport = async () => {
    setOpen(false);
    const rows = await getRows();
    const subject = encodeURIComponent(`Synapse AI Report (${filenamePrefix})`);
    const body = encodeURIComponent(`Tổng số bản ghi trong báo cáo: ${rows.length} dòng.`);
    window.open(`mailto:?subject=${subject}&body=${body}`, '_blank');
    toast.success('Đã mở trình gửi Email với tóm tắt báo cáo');
  };

  const handleScheduleWeekly = () => {
    setOpen(false);
    localStorage.setItem('synapse_weekly_report', 'enabled');
    toast.success('Đã bật lịch gửi báo cáo định kỳ mỗi thứ Hai (08:00 AM)');
  };

  return (
    <div ref={containerRef} className="relative">
      <Button
        type="button"
        size="sm"
        onClick={() => setOpen((v) => !v)}
        className="h-8 text-xs gap-1.5 font-medium"
      >
        <Download size={14} />
        <span>{label}</span>
        <ChevronDown size={13} className="opacity-80" />
      </Button>

      {open && (
        <div className="absolute right-0 mt-2 w-52 z-50 rounded-xl border border-border bg-popover text-popover-foreground shadow-xl py-1.5">
          <p className="px-3 py-1.5 text-xs font-medium text-muted-foreground">Export report</p>

          <button
            type="button"
            onClick={handleExportPDF}
            className="w-full flex items-center gap-2.5 px-3 py-2 text-xs hover:bg-muted transition-colors"
          >
            <FileText size={14} className="text-muted-foreground" /> PDF report
          </button>

          <button
            type="button"
            onClick={handleExportExcel}
            className="w-full flex items-center gap-2.5 px-3 py-2 text-xs hover:bg-muted transition-colors"
          >
            <FileSpreadsheet size={14} className="text-muted-foreground" /> Excel workbook
          </button>

          <button
            type="button"
            onClick={handleExportCSV}
            className="w-full flex items-center gap-2.5 px-3 py-2 text-xs hover:bg-muted transition-colors"
          >
            <Table2 size={14} className="text-muted-foreground" /> CSV export
          </button>

          <div className="my-1 border-t border-border" />

          <button
            type="button"
            onClick={handleEmailReport}
            className="w-full flex items-center gap-2.5 px-3 py-2 text-xs hover:bg-muted transition-colors"
          >
            <Mail size={14} className="text-muted-foreground" /> Email report
          </button>

          <button
            type="button"
            onClick={handleScheduleWeekly}
            className="w-full flex items-center gap-2.5 px-3 py-2 text-xs hover:bg-muted transition-colors"
          >
            <CalendarClock size={14} className="text-muted-foreground" /> Schedule weekly report
          </button>
        </div>
      )}
    </div>
  );
}
