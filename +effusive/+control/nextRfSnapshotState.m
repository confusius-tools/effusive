function [publish, handled] = nextRfSnapshotState(showRfCommand, handled, frameReady)
% Decide whether the current frame should publish an RF snapshot.
%
% The viewer holds `show_rf` at 1 until the snapshot has arrived, so a request is a
% level, not a one-shot edge. It is served on the first frame that has data to show,
% and only once. A frame without display output, such as the one that applies a new
% SVD threshold, leaves the request pending for the next frame instead of dropping
% it.
%
% Parameters
% ----------
% showRfCommand : logical
%     Value of `show_rf` in the command segment.
% handled : logical
%     Whether the request that is currently held up has already been served.
% frameReady : logical
%     Whether this frame has display data.
%
% Returns
% -------
% publish : logical
%     Whether to publish a snapshot with this frame.
% handled : logical
%     Updated flag to pass back in on the next frame.
arguments
    showRfCommand (1, 1) logical
    handled (1, 1) logical
    frameReady (1, 1) logical
end
    if ~showRfCommand
        publish = false;
        handled = false;
        return;
    end
    publish = ~handled && frameReady;
    handled = handled || publish;
end
