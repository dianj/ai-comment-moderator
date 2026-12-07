<?php
/**
 * Checks of the moderator's webhook, without WordPress, so they can be tested on their own
 * (tests/signature-test.php).
 */

if ( ! defined( 'ABSPATH' ) && ! defined( 'AI_MODERATOR_TESTING' ) ) {
	exit;
}

/** How old a webhook may be, in seconds: an older (replayed) one is refused. */
const AI_MODERATOR_MAX_AGE = 300;

/**
 * True if the body was signed with the site's key less than AI_MODERATOR_MAX_AGE seconds ago.
 * Signature: "sha256=" . HMAC-SHA256(key, timestamp . "." . body), as moderator/webhooks.py sends it.
 */
function ai_moderator_signature_ok( string $key, string $timestamp, string $body, string $signature, int $now ): bool {
	if ( '' === $key || ! ctype_digit( $timestamp ) || abs( $now - (int) $timestamp ) > AI_MODERATOR_MAX_AGE ) {
		return false;
	}
	$expected = 'sha256=' . hash_hmac( 'sha256', $timestamp . '.' . $body, $key );
	return hash_equals( $expected, $signature );
}

/**
 * True if a webhook's event id is above the last one applied to the comment: a captured older decision (an APPROVED
 * sent before a later deletion) cannot be replayed within the signature's time window.
 */
function ai_moderator_is_newer( int $event_id, int $last_applied ): bool {
	return $event_id > 0 && $event_id > $last_applied;
}

/** The moderator's decision -> what WordPress does with the comment, or null for an unknown status. */
function ai_moderator_wp_action( string $status ): ?string {
	$actions = array(
		'APPROVED' => 'approve',
		'REJECTED' => 'trash',
		'DELETED'  => 'delete',
	);
	return $actions[ $status ] ?? null;
}
