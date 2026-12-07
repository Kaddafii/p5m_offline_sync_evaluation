<?php

namespace Database\Seeders;

use App\Models\JobTitle;
use App\Models\MeetingType;
use App\Models\User;
use App\Models\UserRole;
use Illuminate\Database\Seeder;
use Illuminate\Support\Facades\Hash;
use Illuminate\Support\Str;

/**
 * ExperimentSeeder
 * ----------------
 * Menyiapkan data awal untuk eksperimen validasi sinkronisasi.
 * Membuat dua operator, lima peserta, dan dua jenis pertemuan.
 * Semua password: password123
 *
 * Jalankan:
 *   php artisan db:seed --class=ExperimentSeeder
 *
 * Setelah eksperimen selesai, hapus data uji:
 *   php artisan tinker
 *   >>> App\Models\UserRole::whereIn('user_id', App\Models\User::where('nip','like','EXP\_%')->pluck('id'))->delete();
 *   >>> App\Models\User::where('nip','like','EXP\_%')->forceDelete();
 *
 * Seeder ini idempotent, aman dijalankan berulang.
 */
class ExperimentSeeder extends Seeder
{
    public function run(): void
    {
        $password = 'password123';

        $jobTitleId = JobTitle::first()->id
            ?? JobTitle::create(['name' => 'ICT Technician'])->id;

        // Jenis pertemuan
        $st = MeetingType::updateOrCreate(
            ['code' => 'ST'],
            [
                'name'          => 'Safety Talk',
                'description'   => 'Pertemuan keselamatan kerja mingguan',
                'schedule_rule' => 'specific_day',
                'schedule_day'  => 'kamis',
                'is_active'     => true,
            ]
        );
        $tbt = MeetingType::updateOrCreate(
            ['code' => 'TBT'],
            [
                'name'          => 'ToolBox Talk',
                'description'   => 'Briefing harian K3 kecuali Kamis',
                'schedule_rule' => 'daily_except',
                'schedule_day'  => 'kamis',
                'is_active'     => true,
            ]
        );

        // Helper pembuat user + role
        $mk = function (string $nip, string $name, string $role) use ($jobTitleId, $password): User {
            $user = User::firstOrCreate(
                ['nip' => $nip],
                [
                    'uuid'         => (string) Str::uuid(),
                    'name'         => $name,
                    'email'        => strtolower($nip) . '@exp.local',
                    'password'     => Hash::make($password),
                    'job_title_id' => $jobTitleId,
                    'department'   => 'ICT',
                    'is_active'    => true,
                ]
            );
            if (!UserRole::where('user_id', $user->id)->where('role', $role)->exists()) {
                UserRole::create(['user_id' => $user->id, 'role' => $role]);
            }
            return $user;
        };

        $op1 = $mk('EXP_OP1', 'Experiment Operator 1', 'operator');
        $op2 = $mk('EXP_OP2', 'Experiment Operator 2', 'operator');

        $participants = [];
        for ($i = 1; $i <= 5; $i++) {
            $participants[] = $mk(sprintf('EXP_U%d', $i), "Experiment User {$i}", 'ict');
        }

        // Tulis config untuk driver
        $config = [
            'operator_1'    => ['nip' => $op1->nip, 'id' => $op1->id],
            'operator_2'    => ['nip' => $op2->nip, 'id' => $op2->id],
            'participants'  => array_map(fn(User $u) => ['nip' => $u->nip, 'id' => $u->id], $participants),
            'meeting_types' => ['ST' => $st->id, 'TBT' => $tbt->id],
            'password'      => $password,
        ];
        $path = storage_path('app/experiment_config.json');
        file_put_contents($path, json_encode($config, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES));

        // Ringkasan
        $this->command->info('ExperimentSeeder selesai.');
        $this->command->line('Operator 1  : ' . $op1->nip . ' (id ' . $op1->id . ')');
        $this->command->line('Operator 2  : ' . $op2->nip . ' (id ' . $op2->id . ')');
        foreach ($participants as $p) {
            $this->command->line('Peserta     : ' . $p->nip . ' (id ' . $p->id . ')');
        }
        $this->command->line('MeetingType : ST id ' . $st->id . ', TBT id ' . $tbt->id);
        $this->command->line('Password    : ' . $password);
        $this->command->info('Config driver ditulis ke: ' . $path);
    }
}
