<?php
/**
 * Plugin Name: AI Comment Moderator
 * Description: Checks every new comment with the AI Comment Moderator before it is published. Clean comments go live,
 *              harmful ones are refused with a reason, unclear ones wait as pending until a moderator decides there.
 * Version:     0.1.0
 * Requires PHP: 8.1
 * License:     MIT
 */

if ( ! defined( 'ABSPATH' ) ) {
	exit;
}

require_once __DIR__ . '/signature.php';

final class AI_Comment_Moderator {

	/** The moderator's id of the comment being saved, from pre_comment_approved to comment_post. */
	private static ?int $pending_id = null;

	/**
	 * The answer for the comment being saved. WordPress 6.7+ applies pre_comment_approved twice for one comment
	 * (wp_new_comment checks the data again after its filters): the second time gets the same answer, without asking
	 * the moderator again (that would run the model twice and leave a second queue entry no comment points to).
	 * Keyed by post, parent and e-mail, not by the text: the filters in between may change the text (kses removes
	 * tags). Cleared when the comment is saved; a refusal is not kept (WordPress stops there).
	 *
	 * @var array{0: string, 1: int, 2: ?int}|null  [comment key, answer, moderator id]
	 */
	private static ?array $last = null;

	public static function init(): void {
		add_filter( 'pre_comment_approved', array( __CLASS__, 'check_comment' ), 99, 2 );
		add_action( 'comment_post', array( __CLASS__, 'remember_id' ), 10, 1 );
		add_action( 'rest_api_init', array( __CLASS__, 'register_webhook' ) );
		add_action( 'admin_init', array( __CLASS__, 'register_settings' ) );
		add_action( 'admin_menu', array( __CLASS__, 'add_settings_page' ) );
	}

	/**
	 * Before WordPress saves a comment: 1 = publish, 0 = hold as pending, WP_Error = refuse with the reason.
	 * Fails closed: if the moderator cannot be reached, the comment waits as pending.
	 */
	public static function check_comment( $approved, array $commentdata ) {
		self::$pending_id = null;
		if ( in_array( $approved, array( 'spam', 'trash' ), true ) || current_user_can( 'moderate_comments' ) ) {
			return $approved;     // another filter (an anti-spam plugin) already decided, or a site moderator wrote it
		}
		$key = (int) ( $commentdata['comment_post_ID'] ?? 0 ) . '|' . (int) ( $commentdata['comment_parent'] ?? 0 ) . '|'
			. strtolower( trim( (string) wp_unslash( $commentdata['comment_author_email'] ?? '' ) ) );
		if ( null !== self::$last && self::$last[0] === $key ) {
			self::$pending_id = self::$last[2];
			return self::$last[1];
		}
		$answer     = self::ask_moderator( $commentdata );
		self::$last = is_wp_error( $answer ) ? null : array( $key, $answer, self::$pending_id );
		return $answer;
	}

	/** One call to the moderator: 1 = publish, 0 = hold as pending, WP_Error = refuse with the reason. */
	private static function ask_moderator( array $commentdata ) {
		$url = rtrim( (string) get_option( 'ai_moderator_url', '' ), '/' );
		$key = (string) get_option( 'ai_moderator_key', '' );
		if ( '' === $url || '' === $key ) {
			return 0;
		}
		$response = wp_remote_post(
			$url . '/api/v1/moderate',
			array(
				'timeout' => 30,
				'headers' => array(
					'Content-Type' => 'application/json',
					'X-API-Key'    => $key,
				),
				'body'    => wp_json_encode(
					array(
						// WordPress passes comment data slashed (wp_slash): send the text as the visitor wrote it.
						'author'   => (string) wp_unslash( $commentdata['comment_author'] ?? '' ),
						'content'  => (string) wp_unslash( $commentdata['comment_content'] ?? '' ),
						'post_ref' => 'post-' . (int) ( $commentdata['comment_post_ID'] ?? 0 ),
					)
				),
			)
		);
		if ( is_wp_error( $response ) || 200 !== wp_remote_retrieve_response_code( $response ) ) {
			return 0;
		}
		$verdict = json_decode( wp_remote_retrieve_body( $response ), true );
		$status  = is_array( $verdict ) ? ( $verdict['status'] ?? '' ) : '';
		if ( 'APPROVED' === $status ) {
			self::$pending_id = isset( $verdict['id'] ) ? (int) $verdict['id'] : null;
			return 1;
		}
		if ( 'REJECTED' === $status ) {
			$reason = (string) ( $verdict['reason'] ?? '' );
			return new WP_Error( 'ai_moderator_rejected', esc_html( '' !== $reason ? $reason : 'The comment was not published.' ), 403 );
		}
		self::$pending_id = isset( $verdict['id'] ) ? (int) $verdict['id'] : null;
		return 0;              // NEEDS_REVIEW, or an answer this plugin does not know
	}

	/** Keeps the moderator's id with the saved comment, so a later decision can find it. */
	public static function remember_id( int $comment_id ): void {
		self::$last = null;      // the comment is saved: the next one is asked about again
		if ( null !== self::$pending_id ) {
			add_comment_meta( $comment_id, '_ai_moderator_id', self::$pending_id, true );
			self::$pending_id = null;
		}
	}

	public static function register_webhook(): void {
		register_rest_route(
			'ai-moderator/v1',
			'/decision',
			array(
				'methods'             => 'POST',
				'callback'            => array( __CLASS__, 'receive_decision' ),
				'permission_callback' => '__return_true',   // checked by the signature inside
			)
		);
	}

	/** A moderator decided on a pending comment: approve it, move it to the trash, or delete it. */
	public static function receive_decision( WP_REST_Request $request ) {
		$body = $request->get_body();
		if ( ! ai_moderator_signature_ok(
			(string) get_option( 'ai_moderator_key', '' ),
			(string) $request->get_header( 'x_moderator_timestamp' ),
			$body,
			(string) $request->get_header( 'x_moderator_signature' ),
			time()
		) ) {
			return new WP_Error( 'ai_moderator_signature', 'Invalid or expired signature.', array( 'status' => 401 ) );
		}
		$data   = json_decode( $body, true );
		$action = ai_moderator_wp_action( (string) ( $data['status'] ?? '' ) );
		$ids    = get_comments(
			array(
				'meta_key'   => '_ai_moderator_id',
				'meta_value' => (string) (int) ( $data['id'] ?? 0 ),
				'status'     => 'any',      // 'all' is approved + pending only; a rejected comment is in the trash
				'number'     => 1,
				'fields'     => 'ids',
			)
		);
		if ( null === $action || empty( $ids ) ) {
			return new WP_Error( 'ai_moderator_unknown', 'Unknown comment or decision.', array( 'status' => 404 ) );
		}
		$comment_id = (int) $ids[0];
		$event_id   = (int) ( $data['event_id'] ?? 0 );
		if ( ! ai_moderator_is_newer( $event_id, (int) get_comment_meta( $comment_id, '_ai_moderator_event', true ) ) ) {
			return new WP_Error( 'ai_moderator_stale', 'An older or repeated decision.', array( 'status' => 409 ) );
		}
		if ( 'delete' === $action ) {
			wp_delete_comment( $comment_id, true );
		} else {
			update_comment_meta( $comment_id, '_ai_moderator_event', $event_id );
			wp_set_comment_status( $comment_id, $action );
		}
		return new WP_REST_Response( null, 204 );
	}

	public static function register_settings(): void {
		register_setting( 'ai_moderator', 'ai_moderator_url', array( 'sanitize_callback' => 'esc_url_raw' ) );
		register_setting( 'ai_moderator', 'ai_moderator_key', array( 'sanitize_callback' => array( __CLASS__, 'sanitize_key' ) ) );
	}

	/**
	 * The settings page never prints the stored key (it signs the webhooks), so its field comes back empty: an empty
	 * value keeps the stored key, anything else replaces it.
	 */
	public static function sanitize_key( $value ): string {
		$value = sanitize_text_field( (string) $value );
		return '' === $value ? (string) get_option( 'ai_moderator_key', '' ) : $value;
	}

	public static function add_settings_page(): void {
		add_options_page( 'AI Comment Moderator', 'AI Comment Moderator', 'manage_options', 'ai-moderator', array( __CLASS__, 'settings_page' ) );
	}

	public static function settings_page(): void {
		?>
		<div class="wrap">
			<h1>AI Comment Moderator</h1>
			<form method="post" action="options.php">
				<?php settings_fields( 'ai_moderator' ); ?>
				<table class="form-table" role="presentation">
					<tr>
						<th scope="row"><label for="ai_moderator_url">Moderator URL</label></th>
						<td><input id="ai_moderator_url" name="ai_moderator_url" type="url" class="regular-text"
								value="<?php echo esc_attr( get_option( 'ai_moderator_url', '' ) ); ?>"></td>
					</tr>
					<tr>
						<th scope="row"><label for="ai_moderator_key">Site key</label></th>
						<td><input id="ai_moderator_key" name="ai_moderator_key" type="password" class="regular-text"
								value="" autocomplete="new-password"
								<?php if ( '' !== (string) get_option( 'ai_moderator_key', '' ) ) : ?>
									placeholder="Saved: leave empty to keep it" aria-describedby="ai_moderator_key_note"
								<?php endif; ?>>
							<?php if ( '' !== (string) get_option( 'ai_moderator_key', '' ) ) : ?>
								<p class="description" id="ai_moderator_key_note">A key is saved; it is not shown. Type a new key to replace it, or leave empty to keep it.</p>
							<?php endif; ?></td>
					</tr>
				</table>
				<p>Webhook for the moderator's <code>CLIENT_WEBHOOKS</code>:
					<code><?php echo esc_html( rest_url( 'ai-moderator/v1/decision' ) ); ?></code></p>
				<?php submit_button(); ?>
			</form>
		</div>
		<?php
	}
}

AI_Comment_Moderator::init();
