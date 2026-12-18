<?php
// Configures the Moodle sandbox for VivaIQ. Safe to run more than once.
//
//   docker exec vivaiq-moodle php /opt/vivaiq/setup_lti.php
//
// Registers VivaIQ as an LTI 1.3 external tool (with deep linking and grade services), creates a
// course with a teacher and two students, adds one VivaIQ activity, and prints the values VivaIQ
// needs (issuer, client id, deployment id) as JSON on the last line.

define('CLI_SCRIPT', true);

require('/var/www/html/config.php');
require_once($CFG->libdir . '/clilib.php');
require_once($CFG->libdir . '/enrollib.php');
require_once($CFG->dirroot . '/user/lib.php');
require_once($CFG->dirroot . '/course/lib.php');
require_once($CFG->dirroot . '/mod/lti/locallib.php');

[$options] = cli_get_params([
    // Where the browser reaches the VivaIQ backend.
    'tool' => 'http://localhost:8000',
    // Where this Moodle server reaches it (the keyset is fetched server-side).
    'keyset' => 'http://host.docker.internal:8000',
]);
$tool = rtrim($options['tool'], '/') . '/api/v1/lti';
$keyset = rtrim($options['keyset'], '/') . '/api/v1/lti/jwks';

\core\session\manager::set_user(get_admin());

// Moodle refuses outbound requests to private addresses and ports other than 80/443 by default;
// the sandbox has to call VivaIQ on this machine (keyset). Never do this on a real Moodle.
set_config('curlsecurityblockedhosts', '');
set_config('curlsecurityallowedport', '');

function vivaiq_user(string $username, string $first, string $last, string $idnumber): stdClass {
    global $DB, $CFG;
    // example.com is reserved for examples and passes VivaIQ's email check (.test and localhost do not).
    $email = "$username@example.com";
    $existing = $DB->get_record('user', ['username' => $username, 'mnethostid' => $CFG->mnet_localhost_id]);
    if ($existing) {
        if ($existing->email !== $email) {
            $DB->set_field('user', 'email', $email, ['id' => $existing->id]);
            $existing->email = $email;
        }
        return $existing;
    }
    $id = user_create_user((object) [
        'username' => $username,
        'password' => 'Sandbox#2026',
        'firstname' => $first,
        'lastname' => $last,
        'email' => $email,
        'idnumber' => $idnumber,
        'auth' => 'manual',
        'confirmed' => 1,
        'mnethostid' => $CFG->mnet_localhost_id,
    ], true, false);
    return $DB->get_record('user', ['id' => $id], '*', MUST_EXIST);
}

$teacher = vivaiq_user('teacher1', 'Alan', 'Turing', '');
$students = [
    vivaiq_user('student1', 'Ada', 'Lovelace', '21BCS001'),
    vivaiq_user('student2', 'Grace', 'Hopper', '21BCS002'),
];

$course = $DB->get_record('course', ['shortname' => 'CS302']);
if (!$course) {
    $category = $DB->get_field_sql('SELECT MIN(id) FROM {course_categories}');
    $course = create_course((object) [
        'fullname' => 'Computer Networks',
        'shortname' => 'CS302',
        'category' => $category,
        'format' => 'topics',
        'numsections' => 2,
    ]);
}

$manual = enrol_get_plugin('manual');
$instance = $DB->get_record('enrol', ['courseid' => $course->id, 'enrol' => 'manual'], '*', MUST_EXIST);
$manual->enrol_user($instance, $teacher->id, $DB->get_field('role', 'id', ['shortname' => 'editingteacher']));
foreach ($students as $student) {
    $manual->enrol_user($instance, $student->id, $DB->get_field('role', 'id', ['shortname' => 'student']));
}

$type = $DB->get_record('lti_types', ['name' => 'VivaIQ']);
if (!$type) {
    $config = (object) [
        'lti_typename' => 'VivaIQ',
        'lti_description' => 'AI voice viva examiner',
        'lti_toolurl' => "$tool/launch",
        'lti_ltiversion' => LTI_VERSION_1P3,
        'lti_keytype' => LTI_JWK_KEYSET,
        'lti_publickeyset' => $keyset,
        'lti_initiatelogin' => "$tool/login",
        'lti_redirectionuris' => "$tool/launch",
        'lti_contentitem' => 1,
        'lti_toolurl_ContentItemSelectionRequest' => "$tool/launch",
        'lti_launchcontainer' => LTI_LAUNCH_CONTAINER_WINDOW,
        'lti_coursevisible' => LTI_COURSEVISIBLE_ACTIVITYCHOOSER,
        'lti_sendname' => LTI_SETTING_ALWAYS,
        'lti_sendemailaddr' => LTI_SETTING_ALWAYS,
        'lti_acceptgrades' => LTI_SETTING_ALWAYS,
        'lti_forcessl' => 0,
        'lti_customparameters' => '',
        // "Use this service for grade sync and column management"
        'ltiservice_gradesynchronization' => 2,
    ];
    lti_add_type((object) ['state' => LTI_TOOL_STATE_CONFIGURED], $config);
    $type = $DB->get_record('lti_types', ['name' => 'VivaIQ'], '*', MUST_EXIST);
}

// One ready-made activity bound by custom parameter to the VivaIQ subject with code MOODLE101.
// (Teachers would normally add activities with "Select content" instead.)
$lti = $DB->get_record('lti', ['course' => $course->id, 'typeid' => $type->id]);
if (!$lti) {
    $info = create_module((object) [
        'modulename' => 'lti',
        'course' => $course->id,
        'section' => 1,
        'visible' => 1,
        'name' => 'Unit 1 viva (VivaIQ)',
        'introeditor' => ['text' => 'Voice viva on Unit 1.', 'format' => FORMAT_HTML, 'itemid' => 0],
        'showdescription' => 0,
        'typeid' => $type->id,
        'toolurl' => '',
        'securetoolurl' => '',
        'icon' => '',
        'secureicon' => '',
        'launchcontainer' => LTI_LAUNCH_CONTAINER_WINDOW,
        'instructorchoicesendname' => LTI_SETTING_ALWAYS,
        'instructorchoicesendemailaddr' => LTI_SETTING_ALWAYS,
        'instructorchoiceacceptgrades' => LTI_SETTING_ALWAYS,
        'instructorcustomparameters' => 'subject_code=MOODLE101',
        'grade' => 10,
        'cmidnumber' => '',
    ]);
    $lti = $DB->get_record('lti', ['id' => $info->instance], '*', MUST_EXIST);
}
$cm = get_coursemodule_from_instance('lti', $lti->id, $course->id, false, MUST_EXIST);

cli_writeln(json_encode([
    'issuer' => $CFG->wwwroot,
    'client_id' => $type->clientid,
    'deployment_id' => (string) $type->id,
    'course_id' => (int) $course->id,
    'activity_cmid' => (int) $cm->id,
]));
