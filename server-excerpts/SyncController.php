<?php

namespace App\Http\Controllers\Api;

use App\Http\Controllers\Controller;
use App\Http\Helpers\ResponseHelper;
use App\Http\Requests\Api\Sync\SyncDownloadRequest;
use App\Http\Requests\Api\Sync\SyncUploadRequest;
use App\Models\SyncLog;
use App\Services\OperatorSyncService;
use Illuminate\Http\JsonResponse;
use Illuminate\Support\Facades\Log;
use Throwable;

class SyncController extends Controller
{

    private const ERROR_MESSAGE_MAX_LENGTH = 500;

    public function __construct(private OperatorSyncService $syncService) {}

    public function download(SyncDownloadRequest $request): JsonResponse
    {
        $startTime = microtime(true);
        $deviceId = $request->header('X-Device-Id', 'unknown');

        try {
            $data = $this->syncService->getDownloadData($request->last_synced_at);

            $durationMs = (int) ((microtime(true) - $startTime) * 1000);

            SyncLog::create([
                'user_id'       => $request->user()->id,
                'device_id'     => $deviceId,
                'sync_type'     => 'download',
                'entity_type'   => 'mixed',
                'records_count' => count($data['meetings'])
                    + count($data['ffw_declarations'])
                    + count($data['attendances']),
                'success'       => true,
                'duration_ms'   => $durationMs,
            ]);

            return ResponseHelper::success($data, 'Data berhasil diambil untuk sinkronisasi lokal');
        } catch (Throwable $e) {
            $this->logFailure(
                userId: $request->user()->id,
                deviceId: $deviceId,
                syncType: 'download',
                durationMs: (int) ((microtime(true) - $startTime) * 1000),
                exception: $e,
            );


            throw $e;
        }
    }

    public function upload(SyncUploadRequest $request): JsonResponse
    {
        $startTime = microtime(true);
        $deviceId  = $request->device_id ?? $request->header('X-Device-Id', 'unknown');

        try {
            $conflicts = $this->syncService->processUpload(
                $request->validated(),
                $request->device_id,
                $request->user(),
                $startTime,
            );

            $totalConflicts = count($conflicts['meetings'])
                + count($conflicts['ffw_declarations'])
                + count($conflicts['attendances']);

            $message = $totalConflicts > 0
                ? "Sinkronisasi selesai dengan {$totalConflicts} konflik (data server yang digunakan)"
                : "Sinkronisasi berhasil, semua data lokal diterima server";

            return ResponseHelper::success(['conflicts' => $conflicts], $message);
        } catch (Throwable $e) {

            $this->logFailure(
                userId: $request->user()->id,
                deviceId: $deviceId,
                syncType: 'upload',
                durationMs: (int) ((microtime(true) - $startTime) * 1000),
                exception: $e,
            );

            throw $e;
        }
    }


    private function logFailure(
        int $userId,
        string $deviceId,
        string $syncType,
        int $durationMs,
        Throwable $exception,
    ): void {
        try {
            SyncLog::create([
                'user_id'          => $userId,
                'device_id'        => $deviceId,
                'sync_type'        => $syncType,
                'entity_type'      => 'mixed',
                'records_count'    => 0,
                'success'          => false,
                'duration_ms'      => $durationMs,
                'http_status_code' => $this->guessHttpStatus($exception),
                'error_message'    => $this->formatExceptionMessage($exception),
            ]);
        } catch (Throwable $logError) {
            Log::warning('Failed to write sync_log failure entry: ' . $logError->getMessage());
        }
    }


    private function formatExceptionMessage(Throwable $e): string
    {
        $class = class_basename($e);
        $message = $e->getMessage();


        $message = preg_replace(
            "/user\s+'[^']*'@'[^']*'/i",
            "user '[REDACTED]'",
            $message,
        );


        $message = preg_replace_callback(
            '#(?<![\w/])/(?:var|home|opt|tmp|etc|root|usr)/[^\s\)\'\"]+#',
            fn($m) => '[PATH]/' . basename($m[0]),
            $message,
        );

        $message = preg_replace_callback(
            '#[A-Z]:\\\\[^\s\)\'\"]+#i',
            fn($m) => '[PATH]\\' . basename(str_replace('\\', '/', $m[0])),
            $message,
        );

        $message = preg_replace(
            '/password\s*=\s*\S+/i',
            'password=[REDACTED]',
            $message,
        );

        $formatted = "[{$class}] {$message}";

        if (mb_strlen($formatted) > self::ERROR_MESSAGE_MAX_LENGTH) {
            $formatted = mb_substr($formatted, 0, self::ERROR_MESSAGE_MAX_LENGTH - 3) . '...';
        }

        return $formatted;
    }


    private function guessHttpStatus(Throwable $e): int
    {
        if (method_exists($e, 'getStatusCode')) {
            $code = $e->getStatusCode();
            if (is_int($code) && $code >= 100 && $code < 600) {
                return $code;
            }
        }

        return 500;
    }
}
