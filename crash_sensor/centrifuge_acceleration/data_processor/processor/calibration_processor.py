"""
CrashSensor 离心机标定计算引擎与 MTP 模板定位替换处理器
1. 1.5 倍量程折算与带符号补码基准
2. Span 合理性门禁校验 [S_min, S_max]，严防除零与极小值溢出
3. 核心标定公式: round(961 * 2^20 / (Span + 1))
4. before-calibration 模板定位替换 6 处地址
5. CFG22<13> 控制位置位 1 (TRIM 标定使能)
"""

import os
import re
import configparser
from typing import Dict, List, Optional, Tuple, Any


class SpanGateError(ValueError):
    """跨度超出硬件合理性门禁异常"""
    pass


class CalibrationProcessor:
    """
    标定校准计算与 MTP 文件更新器
    """

    DEFAULT_SCALE_FACTOR = 1.5
    DEFAULT_CONST_NUMERATOR = 961 * (2 ** 20)  # 1007681536
    DEFAULT_SPAN_MIN = 600.0
    DEFAULT_SPAN_MAX = 3600.0

    # =========================================================================
    # 硬件底层码值映射规范 (修复问题15-第7项，严格按芯片设计规范注释入源码):
    # 1. 芯片未修调烧录默认状态下，传感器输出 10-bit 十进制范围 [-480, +480] (共 961 码)，
    #    对应芯片内部 data_trans 模块 16-bit 无符号十六进制范围 [0, 65535] (16'h0000 ~ 16'hFFFF，共 65536 码)。
    # 2. 开启快偏使能 FOC_EN (3D = F1，FOC/SOC 均开启) 时，传感器十进制输出 0 对齐内部 16-bit 中点 32767 (16'h7FFF)。
    # 3. 10-bit 十进制净码值 (已扣除各自轴向 0g 零位均值漂移并乘以 1.5 折算至 ±240g) 转为 16-bit 内部码值:
    #       delta_16bit = (val_240g_lsb / 961.0) * 65536.0
    #       min_foc     = round(32767 + neg_240g_lsb / 961.0 * 65536.0)   # 对应 -240g，写入 ADJ_DATA_TRANS_MIN (5B 5A)
    #       max_foc     = round(32767 + pos_240g_lsb / 961.0 * 65536.0)   # 对应 +240g
    # 4. 32-bit 标度因数 ratio 公式:
    #       ratio = round((961 * 2^20) / (max_foc - min_foc + 1))
    #       - ADJ_DATA_TRANS_MAXH (地址 55 54): ratio 高 16 位 ((ratio >> 16) & 0xFFFF)
    #       - ADJ_DATA_TRANS_MAX  (地址 58 57): ratio 低 16 位 (ratio & 0xFFFF)
    # 5. 默认附加控制寄存器: 3D=F1, 3A=24, 39=0E, 37=00, 36=00，且所有写入寄存器十六进制数值均保持大写。
    # =========================================================================
    SENSOR_10BIT_CODE_SPAN = 961.0       # -480 ~ +480 共 961 个十进制码值
    INTERNAL_16BIT_FULL_SCALE = 65536.0  # 0 ~ 65535 共 65536 个内部 16-bit 码值
    INTERNAL_16BIT_ZERO_CODE = 32767.0   # 传感器十进制 0 对应内部 16'h7FFF (32767)
    DEFAULT_EXTRA_REGISTERS = {
        "3d": "F1",
        "3a": "24",
        "39": "0E",
        "37": "00",
        "36": "00",
    }

    # 标定 ADJ 寄存器地址标识
    TARGET_ADDRESSES = {
        "ADJ_MIN": "5B 5A",
        "ADJ_MAX": "58 57",
        "ADJ_MAXH": "55 54",
    }

    def __init__(
        self,
        config_path: Optional[str] = None,
        scale_factor: float = DEFAULT_SCALE_FACTOR,
        const_numerator: int = DEFAULT_CONST_NUMERATOR,
        span_min: float = DEFAULT_SPAN_MIN,
        span_max: float = DEFAULT_SPAN_MAX,
    ):
        self.scale_factor = scale_factor
        self.const_numerator = const_numerator
        self.span_min = span_min
        self.span_max = span_max

        if config_path and os.path.exists(config_path):
            self._load_config(config_path)

    def _load_config(self, config_path: str):
        cfg = configparser.ConfigParser()
        cfg.read(config_path, encoding="utf-8")
        if "Hardware" in cfg:
            self.scale_factor = cfg.getfloat("Hardware", "scale_factor", fallback=self.scale_factor)
        if "Calibration" in cfg:
            self.const_numerator = cfg.getint("Calibration", "const_numerator", fallback=self.const_numerator)
            self.span_min = cfg.getfloat("Calibration", "span_min", fallback=self.span_min)
            self.span_max = cfg.getfloat("Calibration", "span_max", fallback=self.span_max)

    def calculate_adj(
        self,
        pos_160g_mean: float,
        neg_160g_mean: float,
        pos_zero_mean: float = 0.0,
        neg_zero_mean: float = 0.0,
    ) -> Tuple[int, str, float]:
        """
        计算标定跨度与兼容 ADJ 值 (同步扣除正负轴各自的 0g 零位均值漂移误差):
        1. 扣除各自 0g 零位漂移: net_pos = pos_160g - pos_zero, net_neg = neg_160g - neg_zero
        2. 放大至 ±240g 等效值: pos_240g = net_pos * 1.5, neg_240g = net_neg * 1.5
        3. 跨度 Span = pos_240g - neg_240g
        4. 硬件合理性门禁校验: Span in [span_min, span_max]
        5. 返回: (adj_dec, adj_hex, span)
        """
        net_pos_160g = float(pos_160g_mean) - float(pos_zero_mean or 0.0)
        net_neg_160g = float(neg_160g_mean) - float(neg_zero_mean or 0.0)

        # 1. 放大 1.5 倍折算
        pos_240g = net_pos_160g * self.scale_factor
        neg_240g = net_neg_160g * self.scale_factor

        # 2. 跨度 Span
        span = pos_240g - neg_240g

        # 3. 硬件门禁防除零/溢出
        if span < self.span_min or span > self.span_max:
            raise SpanGateError(
                f"Span 门禁触发: 实际跨度 {span:.2f} 不在合理区间 [{self.span_min}, {self.span_max}] 内"
            )

        # 4. 标定公式计算
        diff = span + 1.0
        adj_dec = int(round(self.const_numerator / diff))

        # 限制在 16-bit 寄存器范围 (0 ~ 65535)
        adj_dec_clamped = max(0, min(65535, adj_dec))
        adj_hex = f"{adj_dec_clamped:04X}"

        return adj_dec_clamped, adj_hex, span

    def calculate_calibration_registers(
        self,
        pos_160g_mean: float,
        neg_160g_mean: float,
        pos_zero_mean: float = 0.0,
        neg_zero_mean: float = 0.0,
    ) -> Dict[str, Any]:
        """
        严格依据芯片硬件设计规范计算 3 个 16-bit 标定寄存器 (5B/5A, 58/57, 55/54) 及默认控制寄存器 (3D=F1):
        - 修复问题15-第3项: 先分别扣除正向轴与负向轴各自的 0g 零位均值 (如 -1.x LSB)，消除零偏漂移误差；
        - 修复问题15-第7项: 传感器未修调默认状态下，十六进制 0~65535 对应十进制 -480~+480 (共 961 码)，
          且开启快偏 FOC_EN 时十进制 0 对齐内部 16-bit 码值 32767 (16'h7FFF):
            1) net_pos_160g = pos_160g_mean - pos_zero_mean
               net_neg_160g = neg_160g_mean - neg_zero_mean
            2) pos_240g = net_pos_160g * 1.5, neg_240g = net_neg_160g * 1.5
            3) 10-bit 转为 16-bit 内部 FOC 码值:
               max_foc = round(32767 + pos_240g / 961 * 65536)
               min_foc = round(32767 + neg_240g / 961 * 65536)
            4) ADJ_DATA_TRANS_MIN  (地址 5B 5A) = min_foc (16-bit 无符号十六进制，全部大写)
            5) ratio (32-bit) = round((961 * 2^20) / (max_foc - min_foc + 1))
               ADJ_DATA_TRANS_MAXH (地址 55 54) = (ratio >> 16) & 0xFFFF (高 16 位)
               ADJ_DATA_TRANS_MAX  (地址 58 57) = ratio & 0xFFFF          (低 16 位)
            6) 默认附加控制寄存器: 3D = F1 (开启 FOC/SOC)，全部十六进制保持大写。
        """
        pos_z = float(pos_zero_mean or 0.0)
        neg_z = float(neg_zero_mean or 0.0)

        # 1. 扣除各轴各自 0g 零位漂移误差
        net_pos_160g = float(pos_160g_mean) - pos_z
        net_neg_160g = float(neg_160g_mean) - neg_z

        # 2. 1.5 倍量程折算 (±160g -> ±240g)
        pos_240g = net_pos_160g * self.scale_factor
        neg_240g = net_neg_160g * self.scale_factor
        span = pos_240g - neg_240g

        if span < self.span_min or span > self.span_max:
            raise SpanGateError(
                f"Span 门禁触发: 扣零偏折算后实际跨度 {span:.2f} 不在合理区间 [{self.span_min}, {self.span_max}] 内"
            )

        # 3. 10-bit [-480, +480] (961 码) -> 16-bit 内部无符号 [0, 65535] (十进制 0 对应内部 32767 = 16'h7FFF)
        delta_pos_16 = (pos_240g / self.SENSOR_10BIT_CODE_SPAN) * self.INTERNAL_16BIT_FULL_SCALE
        delta_neg_16 = (neg_240g / self.SENSOR_10BIT_CODE_SPAN) * self.INTERNAL_16BIT_FULL_SCALE
        max_foc = max(0, min(65535, int(round(self.INTERNAL_16BIT_ZERO_CODE + delta_pos_16))))
        min_foc = max(0, min(65535, int(round(self.INTERNAL_16BIT_ZERO_CODE + delta_neg_16))))
        span_foc = max_foc - min_foc
        if span_foc <= 0:
            raise SpanGateError(f"16-bit 映射跨度非法: max_foc({max_foc}) <= min_foc({min_foc})")

        # 4. ADJ_DATA_TRANS_MIN (地址 5B 5A): 对应 min_foc 的 16-bit 无符号十六进制
        min_u16 = min_foc & 0xFFFF

        # 5. {ADJ_DATA_TRANS_MAXH, ADJ_DATA_TRANS_MAX}: 32-bit ratio = round(961 * 2^20 / (max_foc - min_foc + 1))
        adj_32 = int(round(self.const_numerator / (float(span_foc) + 1.0)))
        adj_32 = max(0, min(0xFFFFFFFF, adj_32))
        maxh_u16 = (adj_32 >> 16) & 0xFFFF
        max_u16 = adj_32 & 0xFFFF

        # 全部十六进制字节值保持大写，并附带默认控制寄存器 (3D=F1, 3A=24, 39=0E, 37=00, 36=00)
        register_bytes = {
            "5b": f"{(min_u16 >> 8) & 0xFF:02X}",
            "5a": f"{min_u16 & 0xFF:02X}",
            "58": f"{(max_u16 >> 8) & 0xFF:02X}",
            "57": f"{max_u16 & 0xFF:02X}",
            "55": f"{(maxh_u16 >> 8) & 0xFF:02X}",
            "54": f"{maxh_u16 & 0xFF:02X}",
            **self.DEFAULT_EXTRA_REGISTERS,
        }

        return {
            "pos_zero_mean": pos_z,
            "neg_zero_mean": neg_z,
            "net_pos_160g": net_pos_160g,
            "net_neg_160g": net_neg_160g,
            "pos_240g": pos_240g,
            "neg_240g": neg_240g,
            "span": span,
            "min_foc_16bit": min_foc,
            "max_foc_16bit": max_foc,
            "span_foc_16bit": span_foc,
            "adj_min_u16": min_u16,
            "adj_min_hex": f"{min_u16:04X}",
            "adj_32": adj_32,
            "adj_32_hex": f"{adj_32:08X}",
            "adj_maxh_u16": maxh_u16,
            "adj_maxh_hex": f"{maxh_u16:04X}",
            "adj_max_u16": max_u16,
            "adj_max_hex": f"{max_u16:04X}",
            "register_bytes": register_bytes,
        }

    @staticmethod
    def format_register_config_text(register_bytes: Dict[str, str]) -> str:
        """
        将标定寄存器字节字典格式化为产线标准逐行 TXT 文本 (全部保持大写 HEX):
        5B XX
        5A XX
        58 XX
        57 XX
        55 XX
        54 XX
        3D F1
        """
        preferred_order = ["5B", "5A", "58", "57", "55", "54", "3D", "3A", "39", "37", "36"]
        norm = {str(k).strip().upper(): str(v).strip().upper().zfill(2)[-2:] for k, v in register_bytes.items()}
        lines = []
        for addr in preferred_order:
            if addr in norm:
                lines.append(f"{addr} {norm[addr]}")
        for addr, val in norm.items():
            if addr not in preferred_order:
                lines.append(f"{addr} {val}")
        return "\n".join(lines) + ("\n" if lines else "")

    @staticmethod
    def parse_register_config_text(text: str) -> Dict[str, str]:
        """
        解析形如 `5B 59` / `3D F1` / `39 E` 的逐行寄存器配置文本，返回 {addr_lower: val_2hex_UPPER}。
        支持 1 位或 2 位十六进制值自动补零并转为大写 (如 `39 e` -> `{"39": "0E"}`)，忽略空行及注释行。
        """
        reg_map: Dict[str, str] = {}
        line_re = re.compile(r"^\s*([0-9a-fA-F]{2})\s+([0-9a-fA-F]{1,2})(?:\s*(?:#|//).*)?\s*$")
        for raw_line in text.splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#") or stripped.startswith("//"):
                continue
            m = line_re.match(raw_line)
            if m:
                reg_map[m.group(1).lower()] = m.group(2).upper().zfill(2)
        return reg_map

    @classmethod
    def parse_register_config_file(cls, file_path: str) -> Dict[str, str]:
        """从逐行寄存器配置 TXT 文件读取寄存器映射字典"""
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            return cls.parse_register_config_text(f.read())

    @staticmethod
    def patch_register_txt_content(
        original_text: str,
        register_updates: Dict[str, str],
    ) -> Tuple[str, int, List[str]]:
        """
        精准原地替换逐行寄存器 TXT 文本 (如 `5B 01` -> `5B 59`, `3D 00` -> `3D F1`):
        - 严格只修改 register_updates 中指定地址行对应的 2 位十六进制数值，且写入值全部保持大写；
        - 绝对不修改任何其他寄存器行、注释、空行、原有缩进/空格及换行符 (\r\n / \n)！
        返回: (替换后文本, 实际替换次数, 变更记录列表)
        """
        norm_updates = {
            str(k).strip().lower(): str(v).strip().upper().zfill(2)[-2:]
            for k, v in register_updates.items()
            if re.fullmatch(r"[0-9a-fA-F]{2}", str(k).strip())
            and re.fullmatch(r"[0-9a-fA-F]{1,2}", str(v).strip())
        }
        if not norm_updates:
            return original_text, 0, []

        # 精确捕获: 前导空白 + 2位Hex地址 + 分隔空白 + 2位Hex数值 + 剩余行尾(含注释/空白) + 原始换行符
        line_re = re.compile(r"^([ \t]*)([0-9a-fA-F]{2})([ \t]+)([0-9a-fA-F]{2})([^\r\n]*)(\r?\n?)$")
        out_chunks: List[str] = []
        replace_count = 0
        changes: List[str] = []

        for line in original_text.splitlines(keepends=True):
            m = line_re.match(line)
            if m:
                lead_ws, addr_tok, sep_ws, old_val, tail, eol = m.groups()
                addr_key = addr_tok.lower()
                if addr_key in norm_updates:
                    # 修复问题15: 替换写入的十六进制寄存器值全部保持大写 (如 3D F1, 58 C8)
                    new_val_fmt = norm_updates[addr_key].upper()
                    new_line = f"{lead_ws}{addr_tok}{sep_ws}{new_val_fmt}{tail}{eol}"
                    out_chunks.append(new_line)
                    replace_count += 1
                    changes.append(f"{addr_tok} {old_val} -> {addr_tok} {new_val_fmt}")
                    continue
            out_chunks.append(line)

        return "".join(out_chunks), replace_count, changes

    @classmethod
    def patch_register_txt_file(
        cls,
        input_path: str,
        register_updates: Dict[str, str],
        output_path: Optional[str] = None,
    ) -> Tuple[str, int, List[str]]:
        """
        对单个寄存器 TXT 文件执行精准替换并写盘 (保留原始换行符与未修改行字节级一致)。
        若 output_path 为 None，则原地更新 input_path。
        """
        if not os.path.exists(input_path):
            raise FileNotFoundError(f"寄存器 TXT 文件不存在: {input_path}")

        with open(input_path, "r", encoding="utf-8", errors="ignore", newline="") as f:
            original_text = f.read()

        updated_text, count, changes = cls.patch_register_txt_content(original_text, register_updates)
        target = output_path or input_path
        os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
        with open(target, "w", encoding="utf-8", newline="") as f:
            f.write(updated_text)

        return os.path.abspath(target), count, changes

    @classmethod
    def index_per_chip_config_dir(cls, per_chip_config_dir: str) -> Dict[str, Dict[str, str]]:
        """
        扫描并索引芯片标定寄存器配置目录，完整兼容：
        1. 直接选择单个 Calibration_Registers 文件夹；
        2. 选择上层多 LOT 目录 (如 Normal_Lot 或 2026/12/01)，自动递归检测全部
           LOT*/Calibration_Registers 文件夹内的单芯片标定 TXT；
        3. 若上述位置均无文件，兜底扫描子目录内有效寄存器配置 TXT (自动跳过 after-calibration 输出目录)。
        当同一颗芯片在多个 LOT 复测时，按文件修改时间升序覆盖，确保最新 LOT 的标定值生效。
        """
        chip_configs: Dict[str, Dict[str, str]] = {}
        if not per_chip_config_dir or not os.path.isdir(per_chip_config_dir):
            return chip_configs

        direct_txts: List[str] = []
        cal_reg_txts: List[str] = []
        fallback_txts: List[str] = []
        root_abs = os.path.abspath(per_chip_config_dir)

        for dp, dirnames, fns in os.walk(root_abs):
            # 跳过输出目录，避免误把已修改的 after-calibration 当作标定源配置
            dirnames[:] = [
                d for d in dirnames
                if d.lower() not in ("after-calibration", "after_calibration", "__pycache__")
            ]
            rel_parts = [p.lower() for p in os.path.relpath(dp, root_abs).split(os.sep)] if dp != root_abs else []
            in_cal_reg_dir = ("calibration_registers" in rel_parts) or (os.path.basename(dp).lower() == "calibration_registers")
            is_root = (dp == root_abs)

            for fn in fns:
                if not fn.lower().endswith(".txt"):
                    continue
                full_p = os.path.join(dp, fn)
                if is_root:
                    direct_txts.append(full_p)
                elif in_cal_reg_dir:
                    cal_reg_txts.append(full_p)
                else:
                    fallback_txts.append(full_p)

        # 优先使用根目录直接 TXT + 全部 Calibration_Registers 子目录 TXT；若全空再兜底扫描其他子目录
        candidate_files = direct_txts + cal_reg_txts
        if not candidate_files:
            candidate_files = fallback_txts

        # 按修改时间升序排序：同芯片多 LOT 复测时，较新的 LOT 自动覆盖旧 LOT
        def _sort_key(p: str):
            try:
                return (os.path.getmtime(p), p)
            except Exception:
                return (0.0, p)

        for full_p in sorted(candidate_files, key=_sort_key):
            fn = os.path.basename(full_p)
            stem = os.path.splitext(fn)[0]
            chip_key = re.sub(
                r"(_cal_registers|-calibration-data|_calibration_data|-after-calibration|_after_calibration|-cal)$",
                "",
                stem,
                flags=re.IGNORECASE,
            )
            parsed = cls.parse_register_config_file(full_p)
            if parsed:
                chip_configs[chip_key.upper()] = parsed
                chip_configs[stem.upper()] = parsed
                stripped_key = chip_key.upper().lstrip("0")
                if stripped_key:
                    chip_configs[stripped_key] = parsed
                    if re.match(r"^[0-9A-F]{1,12}$", stripped_key):
                        chip_configs[stripped_key.zfill(12)] = parsed
                        if len(stripped_key) <= 11:
                            chip_configs[stripped_key.zfill(11)] = parsed

        return chip_configs

    @classmethod
    def batch_patch_register_files(
        cls,
        target_txt_files: List[str],
        global_updates: Optional[Dict[str, str]] = None,
        per_chip_config_dir: Optional[str] = None,
        output_dir: Optional[str] = None,
        in_place: bool = False,
    ) -> Dict[str, Any]:
        """
        批量精准修改寄存器 TXT 文件:
        - 支持两种模式:
          1. 按芯片名自动匹配 (per_chip_config_dir): 自动兼容单 Calibration_Registers 目录及
             上层多 LOT 目录下的全部 Calibration_Registers 文件夹，读取每颗芯片标定寄存器并精准写回。
          2. 统一规则模式 (global_updates): 将指定的寄存器映射 (如 {"5b": "02"}) 应用到全部选中 txt 文件。
        - 只修改命中地址行的数值，不改动文件中任何其他寄存器或格式。
        """
        # 预索引 per_chip_config_dir (含多 LOT 下全部 Calibration_Registers) 配置文件
        chip_configs: Dict[str, Dict[str, str]] = (
            cls.index_per_chip_config_dir(per_chip_config_dir)
            if per_chip_config_dir
            else {}
        )

        results = []
        modified_files = 0
        total_replacements = 0
        skipped_files = 0

        for src_path in target_txt_files:
            if not os.path.isfile(src_path):
                continue
            fname = os.path.basename(src_path)
            stem = os.path.splitext(fname)[0]
            updates_to_apply: Optional[Dict[str, str]] = None

            if per_chip_config_dir and chip_configs:
                stem_u = stem.upper()
                matched_cfg = None
                if stem_u in chip_configs:
                    matched_cfg = chip_configs[stem_u]
                else:
                    # 尝试前缀/包含匹配 (例如 000300020001-before.txt 匹配 000300020001)
                    for ck, cfg in chip_configs.items():
                        if ck and (stem_u.startswith(ck) or ck in stem_u):
                            matched_cfg = cfg
                            break
                if matched_cfg is not None:
                    # 支持每颗芯片标定寄存器 + 附加统一修改寄存器 (如默认 3D F1 等，不止 6 处)
                    updates_to_apply = dict(matched_cfg)
                    if global_updates:
                        updates_to_apply.update(global_updates)
            elif global_updates:
                updates_to_apply = dict(global_updates)

            if not updates_to_apply:
                skipped_files += 1
                results.append({
                    "source": src_path,
                    "output": None,
                    "replaced_count": 0,
                    "changes": [],
                    "status": "Skipped(未匹配到对应芯片配置)",
                })
                continue

            if in_place:
                out_path = src_path
            else:
                out_root = output_dir or os.path.join(os.path.dirname(os.path.abspath(src_path)), "after-calibration")
                os.makedirs(out_root, exist_ok=True)
                ext = os.path.splitext(fname)[1] or ".txt"
                if stem.lower().endswith("-after-calibration"):
                    out_fname = f"{stem}{ext}"
                else:
                    out_fname = f"{stem}-after-calibration{ext}"
                out_path = os.path.join(out_root, out_fname)

            saved_path, cnt, changes = cls.patch_register_txt_file(src_path, updates_to_apply, output_path=out_path)
            if cnt > 0:
                modified_files += 1
                total_replacements += cnt
            results.append({
                "source": src_path,
                "output": saved_path,
                "replaced_count": cnt,
                "changes": changes,
                "status": "Updated" if cnt > 0 else "NoMatchingAddress",
            })

        return {
            "total_files": len(target_txt_files),
            "modified_files": modified_files,
            "skipped_files": skipped_files,
            "total_replacements": total_replacements,
            "details": results,
        }

    @staticmethod
    def set_cfg22_trim_enable(original_cfg22_val: int) -> int:
        """
        将 CFG22 寄存器的第 13 位 (CFG22<13>) 置 1 (TRIM 使能)
        """
        return original_cfg22_val | (1 << 13)

    def update_mtp_content(self, original_text: str, adj_hex: str) -> Tuple[str, int]:
        """
        在 MTP 模板文本中执行定位与替换:
        1. 替换 6 处修调寄存器值 (MIN, MAX, MAXH 及其镜像行) 为 adj_hex
        2. 将 CFG22<13> 配置为 1 (开启标定 TRIM 使能)
        返回: (更新后文本, 替换点计数)
        """
        updated_lines = []
        replace_count = 0
        lines = original_text.splitlines()

        addr_patterns = [
            re.compile(r"\b5b\s+5a\b", re.IGNORECASE),
            re.compile(r"\b58\s+57\b", re.IGNORECASE),
            re.compile(r"\b55\s+54\b", re.IGNORECASE),
        ]
        cfg22_pattern = re.compile(r"\bCFG22\b", re.IGNORECASE)

        for line in lines:
            new_line = line

            # 1. 检查是否为 ADJ 目标地址行或包含 ADJ 默认值的行
            is_target_addr = any(p.search(line) for p in addr_patterns)
            if is_target_addr:
                # 匹配形如 16h0, 16h0000, 16h3c10, 0x0000 等 16 进制值并替换
                if re.search(r"16h[0-9a-fA-F]+", line):
                    new_line = re.sub(r"16h[0-9a-fA-F]+", f"16h{adj_hex}", line, count=1)
                    replace_count += 1
                elif re.search(r"0x[0-9a-fA-F]+", line):
                    new_line = re.sub(r"0x[0-9a-fA-F]+", f"0x{adj_hex}", line, count=1)
                    replace_count += 1

            # 2. 检查 CFG22 控制位
            if cfg22_pattern.search(line):
                # 提取当前 CFG22 读数并置位第 13 位
                m_16h = re.search(r"16h([0-9a-fA-F]+)", line)
                m_0x = re.search(r"0x([0-9a-fA-F]+)", line)
                if m_16h:
                    curr_val = int(m_16h.group(1), 16)
                    new_val = self.set_cfg22_trim_enable(curr_val)
                    new_line = re.sub(r"16h[0-9a-fA-F]+", f"16h{new_val:04X}", line, count=1)
                    replace_count += 1
                elif m_0x:
                    curr_val = int(m_0x.group(1), 16)
                    new_val = self.set_cfg22_trim_enable(curr_val)
                    new_line = re.sub(r"0x[0-9a-fA-F]+", f"0x{new_val:04X}", line, count=1)
                    replace_count += 1

            updated_lines.append(new_line)

        return "\n".join(updated_lines), replace_count

    def process_mtp_template(self, template_path: str, output_path: str, adj_hex: str) -> bool:
        """
        读取 template_path，定位替换后写入 output_path
        """
        if not os.path.exists(template_path):
            raise FileNotFoundError(f"MTP 标定模板未找到: {template_path}")

        with open(template_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()

        updated_content, replace_count = self.update_mtp_content(content, adj_hex)

        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(updated_content)

        return replace_count > 0
