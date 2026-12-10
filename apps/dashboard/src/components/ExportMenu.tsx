import { useEffect, useRef, useState } from 'react';
import { ChevronDown, Download, FileSpreadsheet, FileText, Table2 } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { apiFetch } from '../lib/api';

export interface ExportRow {
  [key: string]: string | number | boolean | null | undefined;
}

interface ExportMenuProps {
  filenamePrefix: string;
  getRows?: () => Promise<ExportRow[]> | ExportRow[];
  serverUrl?: (fmt: 'csv' | 'xlsx') => string;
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

export default function ExportMenu({ filenamePrefix, getRows, serverUrl, label = 'Xuất báo cáo' }: ExportMenuProps) {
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

  const triggerServerDownload = async (fmt: 'csv' | 'xlsx') => {
    if (!serverUrl) return false;
    try {
      const response = await apiFetch(serverUrl(fmt));
      if (!response.ok) throw new Error();
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement('a');
      link.href = url;
      link.download = `${filenamePrefix}.${fmt}`;
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch {
      toast.error('Không tải được báo cáo.');
    }
    return true;
  };

  const handleExportCSV = async () => {
    setOpen(false);
    if (await triggerServerDownload('csv')) return;
    if (!getRows) return;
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
    if (await triggerServerDownload('xlsx')) return;
    if (!getRows) return;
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
        <div className="absolute right-0 mt-2 w-48 z-50 rounded-xl border border-border bg-popover text-popover-foreground shadow-xl py-1.5">
          <p className="px-3 py-1.5 text-xs font-medium text-muted-foreground">Định dạng xuất</p>

          <button
            type="button"
            onClick={handleExportPDF}
            className="w-full flex items-center gap-2.5 px-3 py-2 text-xs hover:bg-muted transition-colors"
          >
            <FileText size={14} className="text-muted-foreground" /> In / Lưu PDF
          </button>

          <button
            type="button"
            onClick={handleExportExcel}
            className="w-full flex items-center gap-2.5 px-3 py-2 text-xs hover:bg-muted transition-colors"
          >
            <FileSpreadsheet size={14} className="text-muted-foreground" /> {serverUrl ? 'Bảng tính Excel (.xlsx)' : 'Bảng tính Excel'}
          </button>

          <button
            type="button"
            onClick={handleExportCSV}
            className="w-full flex items-center gap-2.5 px-3 py-2 text-xs hover:bg-muted transition-colors"
          >
            <Table2 size={14} className="text-muted-foreground" /> Tệp CSV
          </button>
        </div>
      )}
    </div>
  );
}
