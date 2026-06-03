#!/usr/bin/env bash
# PostgreSQL 逻辑备份 → S3, 带保留策略。建议 cron 每天跑。
# 依赖: pg_dump, aws cli (或 mc for MinIO)。
#
# 环境变量:
#   PGHOST / PGPORT / PGUSER / PGPASSWORD / PGDATABASE
#   S3_BUCKET            如 s3://seerfar-backups
#   RETENTION_DAYS       本地保留天数 (默认 7)
#   AWS_* / S3 endpoint  按你的对象存储配置
#
# 注意: 逻辑备份是兜底; 生产应同时启用 WAL 归档 (wal-g / pgbackrest) 实现 PITR,
#       见 docs/ENTERPRISE_DEPLOYMENT.md §11。
set -euo pipefail

: "${PGDATABASE:=seerfar}"
: "${RETENTION_DAYS:=7}"
: "${S3_BUCKET:?需要设置 S3_BUCKET}"

TS="$(date +%Y%m%d_%H%M%S)"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/seerfar}"
mkdir -p "$BACKUP_DIR"
FILE="$BACKUP_DIR/seerfar_${TS}.dump"

echo "[backup] pg_dump → $FILE"
# -Fc 自定义格式 (压缩 + 可并行 restore)
pg_dump -Fc -f "$FILE" "$PGDATABASE"

echo "[backup] gpg 加密 (可选; 设了 BACKUP_GPG_RECIPIENT 才加密)"
if [[ -n "${BACKUP_GPG_RECIPIENT:-}" ]]; then
  gpg --encrypt --recipient "$BACKUP_GPG_RECIPIENT" "$FILE"
  rm -f "$FILE"
  FILE="${FILE}.gpg"
fi

echo "[backup] 上传 → ${S3_BUCKET}/$(basename "$FILE")"
aws s3 cp "$FILE" "${S3_BUCKET}/$(basename "$FILE")"

echo "[backup] 清理本地 > ${RETENTION_DAYS} 天的备份"
find "$BACKUP_DIR" -name 'seerfar_*.dump*' -mtime "+${RETENTION_DAYS}" -delete

echo "[backup] 完成: $(basename "$FILE")"
