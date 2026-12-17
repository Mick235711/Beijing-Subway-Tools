#!/bin/bash
#SBATCH --constraint=xcnf
#SBATCH --partition=long
#SBATCH --mem=750G
#SBATCH --time=23:59:59
#SBATCH --cpus-per-task=32
#SBATCH --output=routing-%j.out
#SBATCH --error=routing-%j.err

set -euo pipefail
cd "${SLURM_SUBMIT_DIR:?Submit this job from the repository root}"

if [[ $# -lt 2 ]]; then
    echo "Usage: sbatch scripts/longest_path.slurm START_STATION END_STATION [...]" >&2
    exit 2
fi
start_station="$1"
end_station="$2"
shift 2
source ../subway-venv/bin/activate
export OMP_NUM_THREADS="${SLURM_CPUS_PER_TASK}"
export PYTHONPATH="${PWD}${PYTHONPATH:+:$PYTHONPATH}"

python3 -u -m src.dist_graph.longest_path \
    --city "北京" --start "$start_station" --end "$end_station" --date 2026-12-17 --time 04:30 \
    --non-repeating --line-requirements each_once --path-mode min \
    --exclude-next-day --exclude-virtual "$@"
