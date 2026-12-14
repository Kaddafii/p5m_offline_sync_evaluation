<?php

namespace App\Services;

use App\Models\Attendance;
use App\Models\FfwDeclaration;
use App\Models\Meeting;
use App\Models\MeetingType;
use App\Models\SyncLog;
use App\Models\User;
use Illuminate\Database\QueryException;
use Illuminate\Support\Carbon;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Storage;

class OperatorSyncService
{
    public function getDownloadData(?string $lastSyncedAt): array
    {

        $users = User::with(['jobTitle', 'roles'])
            ->whereHas('roles', fn($q) => $q->whereIn('role', ['ict', 'operator']))
            ->where('is_active', true)
            ->get();

        $meetingTypes = MeetingType::where('is_active', true)->get();

        if (is_null($lastSyncedAt)) {
            $today = now()->toDateString();

            $meetings = Meeting::whereDate('meeting_date', $today)->get();
            $ffwDeclarations = FfwDeclaration::whereDate('declaration_date', $today)->get();

            $meetingIds = $meetings->pluck('id');
            $attendances = Attendance::whereIn('meeting_id', $meetingIds)->get();

            $deletedRecords = [];
        } else {
            $timestamp = Carbon::parse($lastSyncedAt);

            $meetings = Meeting::where('server_updated_at', '>=', $timestamp)->get();

            $ffwDeclarations = FfwDeclaration::where('server_updated_at', '>=', $timestamp)->get();

            $attendances = Attendance::where('server_updated_at', '>=', $timestamp)->get();

            $deletedMeetings        = Meeting::onlyTrashed()->where('deleted_at', '>=', $timestamp)->get();
            $deletedFfwDeclarations = FfwDeclaration::onlyTrashed()->where('deleted_at', '>=', $timestamp)->get();
            $deletedAttendances     = Attendance::onlyTrashed()->where('deleted_at', '>=', $timestamp)->get();

            $deletedRecords = collect()
                ->merge($deletedMeetings->pluck('uuid')->map(fn($uuid) => ['entity' => 'Meeting', 'uuid' => $uuid]))
                ->merge($deletedFfwDeclarations->pluck('uuid')->map(fn($uuid) => ['entity' => 'FfwDeclaration', 'uuid' => $uuid]))
                ->merge($deletedAttendances->pluck('uuid')->map(fn($uuid) => ['entity' => 'Attendance', 'uuid' => $uuid]))
                ->values()
                ->toArray();
        }

        return [
            'users' => $users,
            'meeting_types' => $meetingTypes,
            'meetings' => $meetings,
            'ffw_declarations' => $ffwDeclarations,
            'attendances' => $attendances,
            'deleted_records' => $deletedRecords,
        ];
    }

    /**
     * Process upload data dari device operator ke server.
     *
     * @param float|null $startTime Timestamp microtime saat request mulai diproses
     *                              (untuk track duration_ms di sync_logs)
     */
    public function processUpload(array $data, string $deviceId, User $user, ?float $startTime = null): array
    {
        return DB::transaction(function () use ($data, $deviceId, $user, $startTime) {
            $lww = filter_var(env('SYNC_LWW', false), FILTER_VALIDATE_BOOLEAN);

            $conflicts = [
                'meetings' => [],
                'ffw_declarations' => [],
                'attendances' => [],
            ];

            if (!empty($data['meetings'])) {
                foreach ($data['meetings'] as $m) {
                    $existing = Meeting::where('uuid', $m['uuid'])->first();

                    if (!$existing) {
                        $signaturePath = null;
                        if (!empty($m['operator_signature_base64'])) {
                            $signaturePath = $this->saveSignature($m['operator_signature_base64'], $m['uuid']);
                        }


                        if (
                            !$lww
                            && !empty($m['meeting_code'])
                            && Meeting::withTrashed()->where('meeting_code', $m['meeting_code'])->exists()
                        ) {
                            $m['meeting_code'] = $this->regenerateMeetingCode(
                                $m['shift'] ?? 'pagi',
                                $m['meeting_date']
                            );
                        }

                        try {
                            Meeting::create(array_merge(
                                collect($m)->except('operator_signature_base64')->toArray(),
                                [
                                    'operator_id'             => $user->id,
                                    'operator_signature_path' => $signaturePath,
                                    'device_id'               => $deviceId,
                                    'is_synced'               => true,
                                    'synced_at'               => now(),
                                    'server_updated_at'       => now(),
                                ]
                            ));
                        } catch (QueryException $e) {

                            if ($this->isUniqueConstraintViolation($e)) {

                                $conflicts['meetings'][] = ['uuid' => $m['uuid'], 'retriable' => true];
                                continue;
                            }
                            throw $e;
                        }
                        continue;
                    }


                    if ((int) $existing->operator_id !== (int) $user->id) {
                        $conflicts['meetings'][] = ['uuid' => $m['uuid'], 'retriable' => true];
                        continue;
                    }


                    $incomingStatus = $m['status'] ?? 'active';
                    if (!$lww && $existing->status === 'closed' && $incomingStatus !== 'closed') {
                        $conflicts['meetings'][] = ['uuid' => $m['uuid'], 'retriable' => true];
                        continue;
                    }


                    if ($existing->status === 'closed' && $incomingStatus === 'closed') {
                        continue;
                    }


                    $signaturePath = $existing->operator_signature_path;
                    if (!empty($m['operator_signature_base64'])) {
                        $signaturePath = $this->saveSignature($m['operator_signature_base64'], $m['uuid']);
                    }

                    $existing->update([
                        'status'                  => $incomingStatus,
                        'closed_at'               => $m['closed_at'] ?? null,
                        'operator_signature_path' => $signaturePath,
                        'is_synced'               => true,
                        'synced_at'               => now(),
                        'server_updated_at'       => now(),
                    ]);
                }
            }
            //3
            if (!empty($data['ffw_declarations'])) {
                foreach ($data['ffw_declarations'] as $f) {
                    $existingFfwByUuid = FfwDeclaration::withTrashed()->where('uuid', $f['uuid'])->first();
                    if ($existingFfwByUuid) {
                        continue;
                    }

                    $exists = FfwDeclaration::where('user_id', $f['user_id'])
                        ->where('declaration_date', $f['declaration_date'])
                        ->exists();

                    if ($exists) {

                        $conflicts['ffw_declarations'][] = ['uuid' => $f['uuid'], 'retriable' => false];
                        continue;
                    }

                    if (isset($f['took_medication']) && !$f['took_medication']) {
                        $f['medication_details'] = null;
                    }

                    if (($f['fill_method'] ?? null) === 'on_site') {
                        $f['filled_by_operator_id'] = $user->id;
                    } else {
                        $f['filled_by_operator_id'] = null;
                    }

                    try {
                        FfwDeclaration::create(array_merge($f, [
                            'device_id' => $deviceId,
                            'is_synced' => true,
                            'synced_at' => now(),
                            'server_updated_at' => now(),
                        ]));
                    } catch (QueryException $e) {
                        if ($this->isUniqueConstraintViolation($e)) {
                            $conflicts['ffw_declarations'][] = ['uuid' => $f['uuid'], 'retriable' => false];
                            continue;
                        }
                        throw $e;
                    }
                }
            }


            if (!empty($data['attendances'])) {
                foreach ($data['attendances'] as $a) {
                    $meeting = Meeting::where('uuid', $a['meeting_uuid'])->first();
                    if (!$meeting) {

                        $conflicts['attendances'][] = ['uuid' => $a['uuid'], 'retriable' => true];
                        continue;
                    }

                    $existingByUuid = Attendance::withTrashed()->where('uuid', $a['uuid'])->first();
                    if ($existingByUuid) {
                        continue;
                    }

                    $existsPair = Attendance::where('meeting_id', $meeting->id)
                        ->where('user_id', $a['user_id'])
                        ->exists();
                    if ($existsPair) {

                        $conflicts['attendances'][] = ['uuid' => $a['uuid'], 'retriable' => false];
                        continue;
                    }

                    // Rekonsiliasi FFW (konsistensi SSOT)

                    $winnerFfw = FfwDeclaration::where('user_id', $a['user_id'])
                        ->where('declaration_date', $meeting->meeting_date)
                        ->first();

                    try {
                        Attendance::create([
                            'uuid' => $a['uuid'],
                            'meeting_id' => $meeting->id,
                            'user_id' => $a['user_id'],
                            'ffw_declaration_id' => $winnerFfw?->id,
                            'is_fit_snapshot' => (!$lww && $winnerFfw)
                                ? $winnerFfw->is_fit
                                : ($a['is_fit_snapshot'] ?? null),
                            'sleep_hours_snapshot' => (!$lww && $winnerFfw)
                                ? $winnerFfw->sleep_hours
                                : ($a['sleep_hours_snapshot'] ?? null),
                            'took_medication_snapshot' => (!$lww && $winnerFfw)
                                ? $winnerFfw->took_medication
                                : ($a['took_medication_snapshot'] ?? null),
                            'is_fasting_snapshot' => (!$lww && $winnerFfw)
                                ? $winnerFfw->is_fasting
                                : ($a['is_fasting_snapshot'] ?? null),
                            'attended_at' => $a['attended_at'],
                            'ffw_filled_on_site' => (!$lww && $winnerFfw)
                                ? ($winnerFfw->fill_method === 'on_site')
                                : ($a['ffw_filled_on_site'] ?? false),
                            'created_by_operator_id' => $user->id,
                            'device_id' => $deviceId,
                            'is_synced' => true,
                            'synced_at' => now(),
                            'server_updated_at' => now(),
                        ]);
                    } catch (QueryException $e) {
                        if ($this->isUniqueConstraintViolation($e)) {
                            $conflicts['attendances'][] = ['uuid' => $a['uuid'], 'retriable' => false];
                            continue;
                        }
                        throw $e;
                    }
                }
            }

            $totalRecords = count($data['meetings'] ?? []) + count($data['ffw_declarations'] ?? []) + count($data['attendances'] ?? []);
            $totalConflicts = count($conflicts['meetings']) + count($conflicts['ffw_declarations']) + count($conflicts['attendances']);

            $durationMs = $startTime !== null
                ? (int) ((microtime(true) - $startTime) * 1000)
                : null;

            SyncLog::create([
                'user_id' => $user->id,
                'device_id' => $deviceId,
                'sync_type' => 'upload',
                'entity_type' => 'mixed',
                'records_count' => $totalRecords,
                'success' => true,
                'duration_ms' => $durationMs,
                'conflict_skipped_count' => $totalConflicts,
                'conflict_uuids' => array_filter($conflicts),
            ]);

            return $conflicts;
        });
    }


    private function saveSignature(string $base64, string $meetingUuid): string
    {
        $base64 = preg_replace('/^data:image\/\w+;base64,/', '', $base64);

        $decoded = base64_decode($base64);
        $path    = "signatures/{$meetingUuid}.png";

        Storage::disk('public')->put($path, $decoded);

        return $path;
    }

    private function isUniqueConstraintViolation(QueryException $e): bool
    {
        return ($e->errorInfo[1] ?? null) === 1062;
    }


    private function regenerateMeetingCode(string $shift, string $meetingDate): string
    {
        $prefix  = $shift === 'pagi' ? 'PGI' : 'MLM';
        $dateStr = Carbon::parse($meetingDate)->format('ymd');
        $pattern = "{$prefix}-{$dateStr}-";

        $usedCodes = Meeting::withTrashed()
            ->where('meeting_code', 'like', $pattern . '%')
            ->pluck('meeting_code');

        $maxSeq = 0;
        foreach ($usedCodes as $code) {
            $parts = explode('-', $code);
            $seq   = (int) end($parts);
            if ($seq > $maxSeq) {
                $maxSeq = $seq;
            }
        }

        $nextSeq = str_pad((string) ($maxSeq + 1), 3, '0', STR_PAD_LEFT);

        return "{$prefix}-{$dateStr}-{$nextSeq}";
    }
}
