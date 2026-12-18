function assertReceiveBufferFits(Resource)
% Fail early if the receive buffer is larger than the Verasonics can fill.
%
% Parameters
% ----------
% Resource : struct
%     VSX resources with `RcvBuffer(1)`.
%
% Raises
% ------
% effusive:receiveBufferTooLarge
%     If one frame, an RF super-frame, is larger than 2 GiB, all frames together
%     are larger than 4 GiB, or the number of frames is odd and not 1.
%
% Notes
% -----
% The Verasonics receive buffer cannot hold a super-frame above 2 GiB. The viewer
% blocks starting in that case (`effusive.budget`), and this is the same limit
% asserted where the sequence is built, in case the sequence is configured another
% way.
%
% The 4 GiB limit on the whole buffer was found on hardware: the transfer into the
% frame that crossed it never completed, and the acquisition stalled there.

    arguments
        Resource (1, 1) struct
    end

    limitBytes = 2^31;
    frameBytes = double(Resource.RcvBuffer(1).rowsPerFrame) ...
        * double(Resource.RcvBuffer(1).colsPerFrame) * 2;  % int16.
    if frameBytes > limitBytes
        error('effusive:receiveBufferTooLarge', ...
            ['One ensemble of RF is %.2f GiB, above the 2 GiB receive buffer limit. ' ...
             'Reduce the ensemble size, the number of angles or the imaging depth.'], ...
            frameBytes / 2^30);
    end
    numFrames = double(Resource.RcvBuffer(1).numFrames);
    if numFrames ~= 1 && mod(numFrames, 2)
        error('effusive:receiveBufferTooLarge', ...
            'VSX needs 1 or an even number of receive frames, not %d.', numFrames);
    end
    totalBytes = frameBytes * numFrames;
    if totalBytes > 2 * limitBytes
        error('effusive:receiveBufferTooLarge', ...
            ['The receive buffer is %.2f GiB, above the 4 GiB the Vantage can fill. ' ...
             'Use fewer frames.'], totalBytes / 2^30);
    end
end
